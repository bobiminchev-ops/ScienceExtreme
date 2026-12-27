"""Connector plugin registry for ScienceExtreme."""

from typing import Dict, Type
from connectors.base_connector import BaseConnector
from connectors.booking.connector import BookingConnector
from connectors.eurostat_aviation.connector import EurostatAviationConnector
from connectors.eurostat_tourism.connector import EurostatTourismConnector
from connectors.eurostat_business.connector import EurostatBusinessConnector
from connectors.google_maps.connector import GoogleMapsConnector
from connectors.ntr_bulgaria.connector import NTRBulgariaConnector
from connectors.nsi_bulgaria.connector import NSIBulgariaConnector
from connectors.oecd_tourism.connector import OECDTourismConnector
from connectors.eu_tourism_dashboard.connector import EUTourismDashboardConnector
from connectors.nacid_ras.connector import NACIDRASConnector
from connectors.nacid_nrs.connector import NACIDNRSConnector


CONNECTOR_REGISTRY: Dict[str, Type[BaseConnector]] = {
    "booking": BookingConnector,
    "google_maps": GoogleMapsConnector,
    "eurostat_aviation": EurostatAviationConnector,
    "eurostat_tourism": EurostatTourismConnector,
    "eurostat_business": EurostatBusinessConnector,
    "ntr_bulgaria": NTRBulgariaConnector,
    "nsi_bulgaria": NSIBulgariaConnector,
    "oecd_tourism": OECDTourismConnector,
    "eu_tourism_dashboard": EUTourismDashboardConnector,
    "nacid_ras": NACIDRASConnector,
    "nacid_nrs": NACIDNRSConnector,
}


def list_connectors() -> Dict[str, str]:
    return {cid: cls.platform_name for cid, cls in CONNECTOR_REGISTRY.items()}


def get_connector(connector_id: str) -> BaseConnector:
    key = connector_id.lower().strip()
    if key not in CONNECTOR_REGISTRY:
        available = ", ".join(CONNECTOR_REGISTRY.keys())
        raise ValueError(f"Unknown connector '{connector_id}'. Available: {available}")
    return CONNECTOR_REGISTRY[key]()
