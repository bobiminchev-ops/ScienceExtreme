"""Abstract BaseConnector interface for ScienceExtreme platform plugins."""

from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Dict, List, Optional


class BaseConnector(ABC):
    """Every platform plugin (Booking.com, Google Maps, Airbnb, etc.) must inherit this class."""

    platform_id: str = "base"
    platform_name: str = "Base Platform"
    rating_scale_max: float = 10.0

    @abstractmethod
    def get_capabilities(self) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def get_selectors(self) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def discover_urls(
        self,
        destination: str,
        category: str,
        filters: Dict[str, Any],
        page: Any,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> List[Dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    async def extract_property(
        self,
        url: str,
        destination_info: Dict[str, Any],
        filters: Dict[str, Any],
        selected_fields: List[str],
        page: Any,
        extended_wait: bool = False,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    async def extract_reviews(
        self,
        url: str,
        destination_info: Dict[str, Any],
        filters: Dict[str, Any],
        review_cfg: Dict[str, Any],
        page: Any,
        property_name: Optional[str] = None,
        already_on_property_page: bool = False,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
        pause_check: Optional[Callable[[], Awaitable[bool]]] = None,
        on_page_progress: Optional[Callable[[int], None]] = None,
    ) -> List[Dict[str, Any]]:
        """Optional ReviewExtreme hook for extracting all guest reviews & management replies."""
        return []

    @abstractmethod
    def extract_country_code(self, url: str) -> Optional[str]:
        raise NotImplementedError
