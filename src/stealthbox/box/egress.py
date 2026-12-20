"""Which way a browser's traffic leaves: the host's own IP ("direct"), the box's proxy
("proxy") or a proxy the owner's directory lists by name (proxy_directory.py), for the
browser's whole life. Its timezone, locale, geolocation and WebRTC address are set from
that IP when it starts, so a browser is started on the egress its site's table entry names
(stealthbox_botcheck.egress), and a site moves when the evidence settles it. The table
chooses between direct and proxy only: a named proxy is a bot's own pick.

    GET  /egress[?site=<site>]   the choice and why; without a site, the table and each egress's exit IP
    GET  /proxies                the proxies a bot may name: the box's own, and the directory's
    POST /egress/report {"site", "egress", "observation"}   what a page showed (the box's API token)
"""

from __future__ import annotations

import asyncio
import hmac
import logging
from collections.abc import Callable
from pathlib import Path

from stealthbox_botcheck import egress as egress_table

from stealthbox.box import cdp
from stealthbox.box.proxy_directory import DirectoryError, NamedProxy, ProxyDirectory

logger = logging.getLogger("stealthbox.box")

DIRECT, PROXY, EGRESSES = egress_table.DIRECT, egress_table.PROXY, egress_table.EGRESSES


class EgressError(Exception):
    """A request names an egress the box cannot give (status 400), or an exit IP or the
    proxy directory's listing cannot be had (status 502)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Egress:
    def __init__(self, table_path: Path, proxy: str | None, find_exit_ip: Callable[[str | None], str | None],
                 default: str | None = None, directory: ProxyDirectory | None = None):
        self.proxy = proxy
        self.directory = directory
        # The egress of the main browser and of a browser opened for no site: the proxy when
        # one is set, unless the owner says "direct" (a proxy kept for the sites asked for).
        self._default = default or (PROXY if proxy else DIRECT)
        self.proxy_for(self._default)
        # Shared by every box on a host when they mount one file: the direct egress is
        # the host's IP, so what one box learns of it holds for all.
        self.table = egress_table.EgressTable(str(table_path), proxy_available=bool(proxy))
        self._find_exit_ip = find_exit_ip
        # This box's exit IP on each egress, which the table keeps evidence by: found
        # the first time the table needs them, then as each browser's launch finds it again.
        self.exit_ips: dict[str, str] = {}
        self._lock = asyncio.Lock()

    def default(self) -> str:
        return self._default

    def proxy_for(self, egress: str) -> str | None:
        if egress == DIRECT:
            return None
        if egress == PROXY:
            if not self.proxy:
                raise EgressError("egress=proxy, but no proxy is configured")
            return self.proxy
        raise EgressError(f"egress must be one of {EGRESSES}")

    async def proxy_url(self, egress: str) -> str | None:
        """The proxy an egress leaves through (None: direct): the box's own, or the one the
        directory lists by that name now."""
        if egress in EGRESSES:
            return self.proxy_for(egress)
        for named in await self.named_proxies():
            if named.name == egress:
                return named.url
        raise EgressError(f"no way out is named {egress}: `stealthbox proxies` lists the proxies there are")

    async def named_proxies(self) -> list[NamedProxy]:
        """What the directory lists now; nothing when no directory is set."""
        if self.directory is None:
            return []
        try:
            return await asyncio.to_thread(self.directory.proxies)
        except DirectoryError as error:
            raise EgressError(str(error), status=502) from error

    async def proxies(self) -> list[dict]:
        """GET /proxies's answer: each proxy a bot may name as an egress, and where it leaves
        from when the directory says. No address: a proxy's can hold its login."""
        own = [{"egress": PROXY, "place": None, "country": None}] if self.proxy else []
        return own + [{"egress": named.name, "place": named.place, "country": named.country}
                      for named in await self.named_proxies()]

    async def exit_ips_now(self) -> dict[str, str]:
        """This box's exit IP on each of its egresses (direct, and proxy when one is set)."""
        async with self._lock:
            wanted = [(DIRECT, None)] + ([(PROXY, self.proxy)] if self.proxy else [])
            for egress, proxy in wanted:
                if egress in self.exit_ips:
                    continue
                found = await asyncio.to_thread(self._find_exit_ip, proxy)
                if not found:
                    raise EgressError(f"the {egress} egress's exit IP could not be found", status=502)
                logger.info("The %s egress leaves from %s", egress, found)
                self.exit_ips[egress] = found
            return dict(self.exit_ips)

    def note_exit_ip(self, egress: str, exit_ip: str) -> None:
        if egress not in EGRESSES:
            # The table keeps evidence by the exit IPs of direct and proxy only.
            return
        if self.exit_ips.get(egress) not in (None, exit_ip):
            # A proxy can hand out another exit: from here on, evidence goes by the new one.
            logger.warning("The %s egress's exit IP is now %s, not %s", egress, exit_ip, self.exit_ips[egress])
        self.exit_ips[egress] = exit_ip

    async def requested(self, egress: str | None, site: str | None) -> str:
        """The egress a request names, itself or by the site it is for; the default when neither."""
        if egress is not None and site is not None:
            raise EgressError("pass egress or site, not both")
        if site is None:
            if egress in EGRESSES:
                self.proxy_for(egress)
            # A named proxy is looked up when a browser is launched on it, not here: a running
            # browser taken up again after a restart is found without asking the directory,
            # so a directory that is down or has changed never closes it.
            return egress or self.default()
        choice = await self.choose(site)
        logger.info("Egress for %s: %s (%s)", choice.site, choice.egress, choice.reason)
        return choice.egress

    async def choose(self, site: str):
        exit_ips = await self.exit_ips_now()
        try:
            # The table's file lock may be another box's: waited for off the event loop.
            return await asyncio.to_thread(self.table.choose, site, exit_ips)
        except ValueError as error:
            raise EgressError(str(error)) from error

    async def describe(self, site: str | None) -> dict:
        """GET /egress's answer."""
        exit_ips = await self.exit_ips_now()
        if site is None:
            return {"exit_ips": exit_ips, **(await asyncio.to_thread(self.table.snapshot))}
        choice = await self.choose(site)
        return {**choice.as_dict(), "exit_ip": exit_ips.get(choice.egress)}

    async def record(self, report: dict) -> tuple[dict, dict]:
        """A report's verdict and what the table did with it."""
        exit_ips = await self.exit_ips_now()
        try:
            verdict = egress_table.classify(report["observation"])
            result = await asyncio.to_thread(self.table.record, report["site"], report["egress"], verdict, exit_ips)
        except (KeyError, ValueError, TypeError) as error:
            raise EgressError(f"bad report: {error}") from error
        return verdict.as_dict(), result


def has_api_token(authorization: str, token_file: Path) -> bool:
    """Whether the request carries the box's API token. The table can be one file every
    box on a host shares, and anything in the box could post to this port, its browser's
    pages included. No token file yet (the API has not started) lets nothing in."""
    try:
        token = token_file.read_text().strip()
    except FileNotFoundError:
        return False
    return bool(token) and hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode())


def cookie_matches(cookie: dict, site: str, names: list[str]) -> bool:
    """A cookie of the site (or a subdomain) with one of the names; a name ending in _ is
    a prefix (a session cookie named <prefix>_<id>)."""
    domain = cookie["domain"].lstrip(".")
    if domain != site and not domain.endswith("." + site):
        return False
    return any(cookie["name"].startswith(name) if name.endswith("_") else cookie["name"] == name for name in names)


async def drop_cookies(port: int, site: str, names: list[str]) -> list[str]:
    """Delete the named cookies of a site from a running browser, so the site judges it
    afresh on its new egress; returns the names deleted. Set again as expired, which
    deletes a cookie (Storage has no delete at browser level)."""
    async with cdp.session(await cdp.browser_session_url(port)) as session:
        cookies = (await session.send("Storage.getCookies"))["cookies"]
        doomed = [cookie for cookie in cookies if cookie_matches(cookie, site, names)]
        if doomed:
            expired = [{key: cookie[key] for key in ("name", "value", "domain", "path", "secure", "httpOnly")
                        if key in cookie} | {"expires": 1} for cookie in doomed]
            await session.send("Storage.setCookies", {"cookies": expired})
    return [cookie["name"] for cookie in doomed]
