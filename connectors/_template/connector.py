"""Template connector for adding new platforms to ScienceExtreme (e.g., Google Maps, Airbnb, TripAdvisor)."""

from typing import Any, Callable, Dict, List, Optional
from connectors.base_connector import BaseConnector


class TemplateConnector(BaseConnector):
    platform_id = "template"
    platform_name = "Template Platform"
    rating_scale_max = 5.0

    def get_capabilities(self) -> Dict[str, Any]:
        return {"platform_id": self.platform_id, "platform_name": self.platform_name, "rating_scale_max": self.rating_scale_max}

    def get_selectors(self) -> Dict[str, Any]:
        return {}

    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        raise NotImplementedError("Implement URL discovery for the new platform.")

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        raise NotImplementedError("Implement profile extraction for the new platform.")

    def extract_country_code(self, url: str) -> Optional[str]:
        return None
