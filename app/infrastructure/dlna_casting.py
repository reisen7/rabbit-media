import hashlib
import html
import socket
import time
import uuid
from typing import Dict, List, Optional
from urllib import request
from urllib.parse import urljoin
from xml.etree import ElementTree

from app.models.casting import CastDevice


SSDP_ADDR = ("239.255.255.250", 1900)
MEDIA_RENDERER_ST = "urn:schemas-upnp-org:device:MediaRenderer:1"


class DlnaCastService:
    def __init__(self) -> None:
        self.devices: Dict[str, CastDevice] = {}

    def discover(self, timeout: float = 2.0) -> List[Dict[str, str]]:
        found: Dict[str, CastDevice] = {}
        for search_target in (MEDIA_RENDERER_ST, "ssdp:all"):
            for location in self._search_locations(search_target, timeout):
                device = self._device_from_location(location)
                if device:
                    found[device.id] = device
        self.devices.update(found)
        return [device.to_dict() for device in found.values()]

    def play(self, device_id: str, media_url: str, title: str, mime_type: str) -> Dict[str, str]:
        device = self.devices.get(device_id)
        if not device:
            raise ValueError("Cast device not found")
        metadata = build_didl_metadata(media_url, title, mime_type)
        self._soap(
            device.control_url,
            "SetAVTransportURI",
            (
                "<InstanceID>0</InstanceID>"
                f"<CurrentURI>{xml_escape(media_url)}</CurrentURI>"
                f"<CurrentURIMetaData>{xml_escape(metadata)}</CurrentURIMetaData>"
            ),
        )
        self._soap(
            device.control_url,
            "Play",
            "<InstanceID>0</InstanceID><Speed>1</Speed>",
        )
        return {"status": "playing", "device": device.to_dict(), "url": media_url}

    def _search_locations(self, search_target: str, timeout: float) -> List[str]:
        message = "\r\n".join(
            [
                "M-SEARCH * HTTP/1.1",
                'HOST: 239.255.255.250:1900',
                'MAN: "ssdp:discover"',
                "MX: 1",
                f"ST: {search_target}",
                "",
                "",
            ]
        ).encode("ascii")
        locations = []
        seen = set()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
            sock.settimeout(0.25)
            sock.sendto(message, SSDP_ADDR)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    data, _addr = sock.recvfrom(65507)
                except socket.timeout:
                    continue
                headers = parse_ssdp_headers(data.decode("utf-8", errors="replace"))
                location = headers.get("location", "").strip()
                if location and location not in seen:
                    seen.add(location)
                    locations.append(location)
        return locations

    def _device_from_location(self, location: str) -> Optional[CastDevice]:
        try:
            req = request.Request(location, headers={"User-Agent": "RabbitMedia/1.0"})
            with request.urlopen(req, timeout=3) as response:
                body = response.read(512 * 1024)
            root = ElementTree.fromstring(body)
        except Exception:
            return None

        device_node = find_first(root, "device")
        if device_node is None:
            return None
        device_type = find_text(device_node, "deviceType")
        if "MediaRenderer" not in device_type:
            return None
        control_url = find_av_transport_control_url(device_node)
        if not control_url:
            return None
        name = find_text(device_node, "friendlyName") or "DLNA Device"
        udn = find_text(device_node, "UDN")
        device_id = stable_device_id(udn or location)
        return CastDevice(
            id=device_id,
            name=name,
            location=location,
            control_url=urljoin(location, control_url),
        )

    def _soap(self, control_url: str, action: str, inner_xml: str) -> None:
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            f'<u:{action} xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            f"{inner_xml}"
            f"</u:{action}>"
            "</s:Body>"
            "</s:Envelope>"
        ).encode("utf-8")
        req = request.Request(
            control_url,
            data=body,
            headers={
                "Content-Type": 'text/xml; charset="utf-8"',
                "SOAPACTION": f'"urn:schemas-upnp-org:service:AVTransport:1#{action}"',
                "User-Agent": "RabbitMedia/1.0",
            },
            method="POST",
        )
        with request.urlopen(req, timeout=5) as response:
            response.read()


def parse_ssdp_headers(text: str) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    for line in text.splitlines()[1:]:
        key, _, value = line.partition(":")
        if key and value:
            headers[key.strip().lower()] = value.strip()
    return headers


def find_first(node: ElementTree.Element, local_name: str) -> Optional[ElementTree.Element]:
    for child in node.iter():
        if child.tag.rsplit("}", 1)[-1] == local_name:
            return child
    return None


def find_text(node: ElementTree.Element, local_name: str) -> str:
    found = find_first(node, local_name)
    return (found.text or "").strip() if found is not None else ""


def find_av_transport_control_url(device_node: ElementTree.Element) -> str:
    for service in device_node.iter():
        if service.tag.rsplit("}", 1)[-1] != "service":
            continue
        if find_text(service, "serviceType") == "urn:schemas-upnp-org:service:AVTransport:1":
            return find_text(service, "controlURL")
    return ""


def stable_device_id(value: str) -> str:
    raw = value.strip()
    if raw.lower().startswith("uuid:"):
        return raw[5:]
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()


def xml_escape(value: str) -> str:
    return html.escape(value, quote=True)


def build_didl_metadata(media_url: str, title: str, mime_type: str) -> str:
    safe_title = xml_escape(title or "Video")
    safe_url = xml_escape(media_url)
    safe_mime = xml_escape(mime_type or "video/mp4")
    return (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<item id="rabbit-media" parentID="0" restricted="1">'
        f"<dc:title>{safe_title}</dc:title>"
        "<upnp:class>object.item.videoItem</upnp:class>"
        f'<res protocolInfo="http-get:*:{safe_mime}:*">{safe_url}</res>'
        "</item>"
        "</DIDL-Lite>"
    )
