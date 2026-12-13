"""Tests for the PJLink status and identity models."""

import pytest

from uc_intg_awol_valerion.const import AwolValerionStates
from uc_intg_awol_valerion.pjlink import (
    EBL_LIST_AETHERION,
    EBL_LIST_VALERION,
    GAMMA_LIST,
    SDR_GAMMA_LIST,
    PJLinkIdentity,
    PJLinkStatus,
    SignalInfo,
)

# The label property of each option list, with every label and its device value.
LABELED_OPTIONS = {
    "aspect_ratio": (
        "aspect_ratio_id",
        {
            "Auto": "0",
            "4:3": "1",
            "Zoom": "2",
            "16:9": "3",
            "21:9": "4",
            "32:9": "5",
            "Anamorphic: 16:9": "6",
            "Anamorphic: 2.39:1": "7",
            "Anamorphic: 1.85:1": "8",
            "Anamorphic: 2.0:1": "9",
        },
    ),
    "color_temperature": (
        "color_temperature_id",
        {"Warm 1": "0", "Warm 2": "1", "Standard": "2", "Cool": "3"},
    ),
    "dynamic_tone_mapping": (
        "dynamic_tone_mapping_id",
        {"Off": "0", "Low": "1", "High": "2"},
    ),
    "gamma": (
        "gamma_id",
        {
            "2.0": "0",
            "2.2": "1",
            "2.4": "2",
            "BT1886": "3",
            "SMTP2084": "4",
            "HLG": "5",
        },
    ),
    "motion_enhancement": (
        "motion_enhancement_id",
        {
            "Off": "0",
            "Custom": "1",
            "Film": "2",
            "Clear": "3",
            "Standard": "4",
            "Smooth": "5",
        },
    ),
}


def test_new_status_is_unreachable() -> None:
    status = PJLinkStatus()

    assert status.power is AwolValerionStates.UNAVAILABLE
    assert status.reachable is False
    assert status.muted is False
    assert status.volume == 0
    assert status.input_list == {}
    assert status.ebl_list == {}
    assert status.picture_mode_list == []
    assert status.signal_info is None


def test_option_lists_read_from_the_projector_are_not_shared() -> None:
    first = PJLinkStatus()
    first.input_list["HDMI 1"] = "31"
    first.ebl_list["Off"] = "0"

    assert PJLinkStatus().input_list == {}
    assert PJLinkStatus().ebl_list == {}


@pytest.mark.parametrize("label", list(LABELED_OPTIONS))
def test_fixed_option_lists_are_read_only(label: str) -> None:
    options = getattr(PJLinkStatus(), label + "_list")

    with pytest.raises(TypeError):
        options["Custom"] = "9"


@pytest.mark.parametrize("label", list(LABELED_OPTIONS))
def test_option_lists_have_the_expected_options(label: str) -> None:
    list_name = label + "_list"
    assert getattr(PJLinkStatus(), list_name) == LABELED_OPTIONS[label][1]


@pytest.mark.parametrize(
    ("label", "id_field", "option", "value"),
    [
        (label, id_field, option, value)
        for label, (id_field, options) in LABELED_OPTIONS.items()
        for option, value in options.items()
    ],
)
def test_option_label_is_looked_up_from_the_id(
    label: str, id_field: str, option: str, value: str
) -> None:
    status = PJLinkStatus()
    setattr(status, id_field, value)

    assert getattr(status, label) == option


@pytest.mark.parametrize("value", [None, "99", ""])
@pytest.mark.parametrize(
    ("label", "id_field"), [(k, v[0]) for k, v in LABELED_OPTIONS.items()]
)
def test_option_label_is_none_for_missing_or_unknown_ids(
    label: str, id_field: str, value: str | None
) -> None:
    status = PJLinkStatus()
    setattr(status, id_field, value)

    assert getattr(status, label) is None


@pytest.mark.parametrize(
    ("ebl_list", "ebl_id", "ebl"),
    [
        (EBL_LIST_VALERION, "3", "High"),
        (EBL_LIST_VALERION, "4", None),
        (EBL_LIST_AETHERION, "4", "On"),
        (EBL_LIST_AETHERION, "0", "Off"),
        ({}, "0", None),
        (EBL_LIST_VALERION, None, None),
    ],
)
def test_ebl_label_depends_on_the_model_list(
    ebl_list: dict[str, str], ebl_id: str | None, ebl: str | None
) -> None:
    assert PJLinkStatus(ebl_id=ebl_id, ebl_list=dict(ebl_list)).ebl == ebl


@pytest.mark.parametrize(
    ("input_id", "source"),
    [("31", "HDMI 1"), ("30", "Home"), ("99", None), (None, None)],
)
def test_input_label_is_looked_up_from_the_input_list(
    input_id: str | None, source: str | None
) -> None:
    status = PJLinkStatus(input_id=input_id, input_list={"HDMI 1": "31", "Home": "30"})

    assert status.input == source
    assert status.source_list == ["HDMI 1", "Home"]


@pytest.mark.parametrize(
    ("signal_info", "allowed"),
    [
        (None, []),
        (SignalInfo(hdr=False), []),
        (SignalInfo(hdr=True), ["Off", "Low", "High"]),
    ],
)
def test_dynamic_tone_mapping_is_only_allowed_for_hdr(
    signal_info: SignalInfo | None, allowed: list[str]
) -> None:
    status = PJLinkStatus(signal_info=signal_info)

    assert status.allowed_dynamic_tone_mapping_list == allowed


@pytest.mark.parametrize(
    ("signal_info", "allowed"),
    [
        (None, []),
        (SignalInfo(hdr=True), []),
        (SignalInfo(hdr=False), ["2.0", "2.2", "2.4", "BT1886"]),
    ],
)
def test_sdr_gamma_modes_are_only_allowed_for_sdr(
    signal_info: SignalInfo | None, allowed: list[str]
) -> None:
    assert PJLinkStatus(signal_info=signal_info).allowed_gamma_list == allowed


def test_sdr_gamma_modes_are_gamma_modes() -> None:
    assert set(SDR_GAMMA_LIST) <= set(GAMMA_LIST)


@pytest.mark.parametrize(
    ("fan_speed", "values", "display"),
    [
        (None, (None, None), None),
        ("", (None, None), None),
        ("1200", ("1200", None), None),
        ("1200 1300", ("1200", "1300"), "F1: 1200 RPM, F2: 1300 RPM"),
        ("1200  1300 1400", ("1200", "1300"), "F1: 1200 RPM, F2: 1300 RPM"),
    ],
)
def test_fan_speed_shows_the_first_two_fans(
    fan_speed: str | None,
    values: tuple[str | None, str | None],
    display: str | None,
) -> None:
    status = PJLinkStatus(fan_speed=fan_speed)

    assert status.fan_rpm_values == values
    assert status.fan_speed_display == display


@pytest.mark.parametrize(
    ("temperature", "values", "display"),
    [
        (None, (None, None), None),
        ("", (None, None), None),
        ("41", ("41", None), None),
        ("41 43", ("41", "43"), "T1: 41°C, T2: 43°C"),
        ("41 43 45", ("41", "43"), "T1: 41°C, T2: 43°C"),
    ],
)
def test_temperature_shows_the_first_two_sensors(
    temperature: str | None,
    values: tuple[str | None, str | None],
    display: str | None,
) -> None:
    status = PJLinkStatus(temperature=temperature)

    assert status.temperature_values == values
    assert status.temperature_display == display


@pytest.mark.parametrize(
    ("signal_info", "text"),
    [
        (SignalInfo(False, "0", "1920x1080"), "1920x1080 | SDR | Rec.709"),
        (SignalInfo(True, "2", "3840x2160"), "3840x2160 | HDR | BT.2020"),
        (SignalInfo(True, "1", "3840x2160"), "3840x2160 | HDR | 1"),
        (SignalInfo(), " | SDR | "),
    ],
)
def test_signal_info_is_pretty_printed(signal_info: SignalInfo, text: str) -> None:
    assert signal_info.pretty_print == text


@pytest.mark.parametrize(
    ("product", "is_aetherion"),
    [
        ("AWOL Aetherion Max", True),
        ("AETHERION", True),
        ("Valerion VisionMaster Max", False),
        ("", False),
    ],
)
def test_aetherion_is_detected_from_the_product_name(
    product: str, is_aetherion: bool
) -> None:
    assert PJLinkIdentity(product=product).is_aetherion is is_aetherion


@pytest.mark.parametrize(
    ("product", "ebl_list"),
    [("Valerion", EBL_LIST_VALERION), ("Aetherion", EBL_LIST_AETHERION)],
)
def test_identity_applies_the_model_dependent_option_lists(
    product: str, ebl_list: dict[str, str]
) -> None:
    identity = PJLinkIdentity(
        product=product, input_ids=["31", "32", "33", "34", "35", "30", "7"]
    )
    status = PJLinkStatus()

    identity.apply_to_status(status)

    assert status.ebl_list == ebl_list
    assert status.ebl_list is not ebl_list
    assert status.input_list == {
        "HDMI 1": "31",
        "HDMI 2": "32",
        "HDMI 3": "33",
        "DP": "34",
        "AV": "35",
        "Home": "30",
        "Input 7": "7",
    }
