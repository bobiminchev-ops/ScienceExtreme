"""ScienceExtreme: Open-source scientific research platform for hospitality and tourism data.

Public Python package entry point for programmatic access and CLI/GUI launching.
"""

from connectors.registry import CONNECTOR_REGISTRY, get_connector, list_connectors
from scienceextreme.api import (
    async_export_package,
    async_fetch,
    build_session_config,
    describe_connector,
    export_package,
    fetch,
)

__version__ = "2.1.0.dev0"
__doi__ = "10.5281/zenodo.25038095"
__concept_doi__ = "10.5281/zenodo.25038094"


def launch_gui() -> None:
    """Launch the CustomTkinter desktop GUI (requires `pip install scienceextreme[gui]`)."""
    from gui.app import launch

    launch()


__all__ = [
    "__version__",
    "__doi__",
    "__concept_doi__",
    "CONNECTOR_REGISTRY",
    "list_connectors",
    "get_connector",
    "describe_connector",
    "build_session_config",
    "fetch",
    "async_fetch",
    "export_package",
    "async_export_package",
    "launch_gui",
]
