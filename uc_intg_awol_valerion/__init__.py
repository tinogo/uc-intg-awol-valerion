"""
Remote Two/3 Integration Driver.

This is the main entry point for the integration driver. It initializes
the driver, sets up logging, and starts the integration API.

:license: Mozilla Public License Version 2.0, see LICENSE for more details.
"""

import asyncio

from ucapi_framework import BaseConfigManager, BaseIntegrationDriver, get_config_path

from uc_intg_awol_valerion.config import AwolValerionConfig
from uc_intg_awol_valerion.device import AwolValerionDevice
from uc_intg_awol_valerion.entities.media_player import AwolValerionMediaPlayer
from uc_intg_awol_valerion.entities.number import AwolValerionNumber, NumberType
from uc_intg_awol_valerion.entities.remote import AwolValerionRemote
from uc_intg_awol_valerion.entities.select import AwolValerionSelect, SelectType
from uc_intg_awol_valerion.entities.sensor import AwolValerionSensor, SensorType
from uc_intg_awol_valerion.setup import AwolValerionSetupFlow


async def _run() -> None:
    """Start the Remote Two/3 integration driver."""
    BaseIntegrationDriver.configure_logging()

    driver = BaseIntegrationDriver(
        device_class=AwolValerionDevice,
        entity_classes=[
            AwolValerionMediaPlayer,
            AwolValerionRemote,
            lambda _device_config, dev: [
                AwolValerionNumber(dev, number_type) for number_type in NumberType
            ],
            lambda _device_config, dev: [
                AwolValerionSelect(dev, select_type) for select_type in SelectType
            ],
            lambda _device_config, dev: [
                AwolValerionSensor(dev, sensor_type) for sensor_type in SensorType
            ],
        ],
    )

    driver.config_manager = BaseConfigManager(
        get_config_path(driver.api.config_dir_path),
        driver.on_device_added,
        driver.on_device_removed,
        config_class=AwolValerionConfig,
    )

    await driver.register_all_device_instances(True)
    setup_handler = AwolValerionSetupFlow.create_handler(driver=driver)

    await driver.api.init("driver.json", setup_handler)
    try:
        await driver.run()
    finally:
        await driver.shutdown()


def main() -> None:
    """Start the entry point in a synchronous fashion."""
    asyncio.run(_run())
