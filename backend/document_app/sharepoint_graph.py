"""Microsoft Graph transport. Only the configured drive can be requested."""

from urllib.parse import quote, urlsplit
from uuid import UUID

import requests
from django.conf import settings


class SyncFailure(Exception):
    pass


class CursorExpired(SyncFailure):
    pass


class ItemGone(SyncFailure):
    pass


class Graph:
    def __init__(self, drive):
        if not drive or drive != settings.SHAREPOINT_DRIVE_ID:
            raise SyncFailure("Library configuration changed.")
        self.root = "https://graph.microsoft.com/v1.0/drives/" + quote(drive, safe="")
        self.token = None

    def authenticate(self):
        tenant = str(UUID(settings.SHAREPOINT_TENANT_ID))
        response = requests.post(
            f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "scope": "https://graph.microsoft.com/.default",
                "client_id": settings.SHAREPOINT_CLIENT_ID,
                "client_secret": settings.SHAREPOINT_CLIENT_SECRET,
            },
            timeout=15,
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise SyncFailure("Provider credentials were rejected.")
        self.token = response.json()["access_token"]

    def get(self, url, *, cursor=False):
        if (
            not url.startswith((self.root + "/", self.root + "?"))
            or urlsplit(url).fragment
        ):
            raise SyncFailure("Provider returned an unexpected continuation.")
        for attempt in range(2):
            if not self.token:
                self.authenticate()
            response = requests.get(
                url,
                headers={"Authorization": "Bearer " + self.token},
                timeout=20,
                allow_redirects=False,
            )
            if response.status_code != 401 or attempt:
                break
            self.token = None
        if cursor and response.status_code == 410:
            raise CursorExpired()
        if response.status_code == 404 and not cursor:
            raise ItemGone()
        if response.status_code != 200:
            raise SyncFailure("Graph access failed. Check the library grant and retry.")
        return response.json()

    def delta(self, cursor):
        if not cursor:
            drive = self.get(self.root + "?$select=id,driveType")
            if (
                drive.get("id") != settings.SHAREPOINT_DRIVE_ID
                or drive.get("driveType") != "documentLibrary"
            ):
                raise SyncFailure(
                    "The selected drive is not a SharePoint document library."
                )
        data = self.get(cursor or self.root + "/root/delta?$top=20", cursor=True)
        next_url = data.get("@odata.nextLink")
        link = next_url or data["@odata.deltaLink"]
        if not link.startswith(self.root + "/") or not isinstance(data["value"], list):
            raise SyncFailure("Invalid delta page.")
        return data["value"], link, bool(next_url)

    def item_url(self, item_id):
        return self.root + "/items/" + quote(item_id, safe="")

    def metadata(self, item_id):
        data = self.get(self.item_url(item_id))
        if (
            data["id"] != item_id
            or data["parentReference"]["driveId"] != settings.SHAREPOINT_DRIVE_ID
        ):
            raise SyncFailure("Item is outside the selected library.")
        return data

    def download(self, item):
        url = item["@microsoft.graph.downloadUrl"]
        dest = urlsplit(url)
        if not (
            dest.scheme == "https"
            and dest.netloc == settings.SHAREPOINT_HOST
            and dest.hostname
            and dest.hostname.endswith(".sharepoint.com")
        ):
            raise SyncFailure("Unapproved download host.")
        # A preauthenticated download URL carries its own authority. Never forward the API bearer.
        with requests.get(
            url, stream=True, allow_redirects=False, timeout=20
        ) as response:
            if response.status_code != 200:
                raise SyncFailure("File download unavailable.")
            data = bytearray()
            for block in response.iter_content(65536):
                if len(data) + len(block) > settings.DOCUMENT_MAX_BYTES:
                    raise SyncFailure("File exceeds the configured upload limit.")
                data.extend(block)
            return bytes(data)

    def readers(self, item_id):
        url = self.item_url(item_id) + "/permissions"
        readers = set()
        visited = set()
        while url:
            if url in visited or len(visited) >= 100:
                raise SyncFailure("Permission enumeration incomplete.")
            visited.add(url)
            page = self.get(url)
            for grant in page["value"]:
                # Links, invitations, groups and expiring grants cannot prove a durable
                # direct user entitlement. A partially understood grant grants nothing.
                if any(
                    key in grant for key in ("link", "invitation", "expirationDateTime")
                ):
                    continue
                if not set(grant.get("roles", ())).intersection(
                    {"read", "write", "owner"}
                ):
                    continue
                identity = grant.get("grantedToV2") or {}
                principal = (identity.get("user") or {}).get("id")
                if principal:
                    try:
                        readers.add(UUID(principal))
                    except ValueError:
                        continue
            url = page.get("@odata.nextLink")
        return readers
