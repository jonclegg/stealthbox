"""A site the bot-check module's egress table starts on the proxy and one it starts direct, taken
from the module, so the tests here name neither (its table is private)."""

from stealthbox_botcheck.egress import SITE_VENDORS, VENDOR_PRIORS

PROXY_SITE = sorted(site for site, vendor in SITE_VENDORS.items() if VENDOR_PRIORS.get(vendor) == "proxy")[0]
DIRECT_SITE = sorted(site for site, vendor in SITE_VENDORS.items() if VENDOR_PRIORS.get(vendor) == "direct")[0]
