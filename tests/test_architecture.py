"""Architecture rules for the integration package, checked with ArchUnitPython."""

import re
from pathlib import Path

import pytest
from archunitpython import assert_passes, metrics, project_files, project_layers
from archunitpython.files.fluentapi.files import FilesShouldCondition

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "uc_intg_awol_valerion"

ENTITIES = tuple(
    f"entities/{name}"
    for name in ("__init__", "media_player", "number", "remote", "select", "sensor")
)
LAYERS: dict[str, tuple[str, ...]] = {
    "const": ("const",),
    "config": ("config",),
    "pjlink": ("pjlink",),
    "device": ("device",),
    "simple_commands": ("simple_commands",),
    "entities": ENTITIES,
    "setup": ("setup",),
    "composition_root": ("__init__",),
    "entry_point": ("__main__",),
}
# Allowlist of the layers each layer may import; anything not listed is a violation.
ALLOWED_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "const": (),
    "config": (),
    "pjlink": ("const",),
    "device": ("const", "config", "pjlink"),
    "simple_commands": ("const", "device"),
    "entities": ("const", "config", "device", "simple_commands"),
    "setup": ("const", "config", "pjlink"),
    "composition_root": (
        "const",
        "config",
        "pjlink",
        "device",
        "simple_commands",
        "entities",
        "setup",
    ),
    "entry_point": ("composition_root",),
}
ALL_MODULES = tuple(module for modules_ in LAYERS.values() for module in modules_)
CORE = (
    *LAYERS["const"],
    *LAYERS["config"],
    *LAYERS["pjlink"],
    *LAYERS["simple_commands"],
)


def modules(*names: str) -> re.Pattern[str]:
    """Match the files of the given package modules by their path inside the package."""
    alternatives = "|".join(re.escape(name) for name in names)
    return re.compile(rf"(^|/){PACKAGE}/({alternatives})\.py$")


def external(*names: str) -> re.Pattern[str]:
    """Match the given top-level external packages and their submodules."""
    alternatives = "|".join(re.escape(name) for name in names)
    return re.compile(rf"^({alternatives})(\.|$)")


def package_files(*names: str) -> FilesShouldCondition:
    return project_files(str(PROJECT_ROOT)).in_path(modules(*names))


def test_every_module_is_assigned_to_a_layer() -> None:
    # Layer rules skip files outside every layer, so make sure every module is
    # covered and every layer entry refers to an existing file.
    package_root = PROJECT_ROOT / PACKAGE
    on_disk = {
        path.relative_to(package_root).with_suffix("").as_posix()
        for path in package_root.rglob("*.py")
    }
    assert sorted(ALL_MODULES) == sorted(on_disk)


def test_every_layer_has_dependency_rules() -> None:
    assert ALLOWED_DEPENDENCIES.keys() == LAYERS.keys()


@pytest.mark.parametrize("layer", LAYERS)
def test_layer_pattern_matches_analysed_files(layer: str) -> None:
    # The layered rule silently ignores a layer whose pattern matches nothing,
    # whereas a file rule reports an empty selection as a violation.
    pattern = modules(*LAYERS[layer])
    assert_passes(package_files(*LAYERS[layer]).should().be_in_path(pattern))


def test_layers_only_depend_on_allowed_layers() -> None:
    architecture = project_layers(str(PROJECT_ROOT))
    for name, names in LAYERS.items():
        architecture = architecture.layer(name).defined_by(modules(*names))
    for name, allowed in ALLOWED_DEPENDENCIES.items():
        architecture = architecture.where_layer(name).may_only_depend_on_layers(
            *allowed
        )
    assert_passes(architecture)


def test_package_has_no_cycles() -> None:
    assert_passes(
        project_files(str(PROJECT_ROOT))
        .in_path(re.compile(rf"(^|/){PACKAGE}/"))
        .should()
        .have_no_cycles()
    )


@pytest.mark.parametrize("entity", ENTITIES)
def test_entities_are_isolated(entity: str) -> None:
    # The layered rule ignores dependencies within a layer, so check them here.
    others = tuple(name for name in ENTITIES if name != entity)
    assert_passes(
        package_files(entity)
        .should_not()
        .depend_on_files()
        .in_path(modules(*others))
        .because("entities talk to the projector only through AwolValerionDevice")
    )


def test_core_does_not_depend_on_ucapi() -> None:
    assert_passes(
        package_files(*CORE, *LAYERS["device"])
        .should_not()
        .depend_on_external_modules()
        .matching(external("ucapi"))
        .because("Remote API types belong to the entity and setup layers")
    )


def test_foundation_and_transport_do_not_depend_on_framework() -> None:
    assert_passes(
        package_files(*CORE)
        .should_not()
        .depend_on_external_modules()
        .matching(external("ucapi", "ucapi_framework"))
        .because("protocol and state logic must stay framework-independent")
    )


def test_modules_stay_small() -> None:
    assert_passes(
        metrics(str(PROJECT_ROOT))
        .in_path(re.compile(rf"(^|/){PACKAGE}/"))
        .count()
        .lines_of_code()
        .should_be_below(1000)
    )
