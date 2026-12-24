"""Brand configuration constants for the EG4 Web Monitor integration.

This module contains all brand-related constants including:
- BrandConfig dataclass for defining brand configurations
- Pre-defined brand configurations (EG4, LuxPower, Fortress)
- Current brand selection and derived constants
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BrandConfig:
    """Configuration for a brand.

    Attributes:
        domain: Home Assistant integration domain (e.g., "eg4_web_monitor")
        brand_name: Full brand name for display (e.g., "EG4 Electronics")
        default_base_url: Default API base URL for this brand
        default_verify_ssl: Default SSL verification setting
        manufacturer: Manufacturer name for device registry
    """

    domain: str
    brand_name: str
    default_base_url: str
    default_verify_ssl: bool
    manufacturer: str


# Brand definitions
BRAND_EG4 = BrandConfig(
    domain="eg4_web_monitor",
    brand_name="EG4 Electronics",
    default_base_url="https://monitor.eg4electronics.com",
    default_verify_ssl=True,
    manufacturer="EG4 Electronics",
)

# Current brand configuration - change this to switch brands
CURRENT_BRAND = BRAND_EG4

# Integration constants derived from brand configuration
DOMAIN = CURRENT_BRAND.domain
DEFAULT_BASE_URL = CURRENT_BRAND.default_base_url
DEFAULT_VERIFY_SSL = CURRENT_BRAND.default_verify_ssl
BRAND_NAME = CURRENT_BRAND.brand_name
MANUFACTURER = CURRENT_BRAND.manufacturer

# Shown on the cloud sign-in forms, which owners of both brands use. BRAND_NAME
# is also in entry titles, so it stays as it is.
CLOUD_BRAND_NAMES = "EG4 / Luxpower"

# Servers offered on the cloud sign-in forms: address -> label
CLOUD_SERVERS = {
    "https://monitor.eg4electronics.com": "EG4 (monitor.eg4electronics.com)",
    "https://us.luxpowertek.com": "Luxpower US (us.luxpowertek.com)",
    "https://eu.luxpowertek.com": "Luxpower EU (eu.luxpowertek.com)",
}
