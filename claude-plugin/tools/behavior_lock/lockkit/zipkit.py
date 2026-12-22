"""Take an export zip apart and put it together again, changed, for the import scenarios.

The zips written here are the same bytes on every run: every member carries a fixed date and
the members are written in a fixed order.
"""

import hashlib
import json
import warnings
import zipfile

MANIFEST = "etta-export.json"
FIXED_DATE = (2031, 3, 3, 15, 0, 0)


def read(path):
    """(manifest, {member name: bytes}) of an export zip. The manifest is not among the members."""
    with zipfile.ZipFile(path) as archive:
        members = dict((info.filename, archive.read(info)) for info in archive.infolist())
    manifest = json.loads(members.pop(MANIFEST).decode("utf-8"))
    return manifest, members


def write(path, manifest, members, first=None, flags=None, methods=None, order=None, twice=None):
    """Write a zip. `manifest` (a dictionary, or bytes written as they are, or None for no
    manifest) goes first unless `first` names another member. `flags` maps a member name to
    flag bits to set (bit 1 marks a member as encrypted), `methods` maps a member name to a
    compression method, `twice` names a member to write a second time."""
    names = list(order or sorted(members))
    if first:
        names.remove(first)
        names.insert(0, first)
    with zipfile.ZipFile(path, "w") as archive:
        def add(name, data):
            info = zipfile.ZipInfo(name, FIXED_DATE)
            info.compress_type = (methods or {}).get(name, zipfile.ZIP_DEFLATED)
            info.external_attr = 0o644 << 16
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")     # a member written twice on purpose draws a warning
                archive.writestr(info, data)
        manifest_written = manifest is None
        for position, name in enumerate(names):
            if not manifest_written and not (first and position == 0):
                add(MANIFEST, manifest if isinstance(manifest, bytes) else _json(manifest))
                manifest_written = True
            add(name, members[name])
            if name == twice:
                add(name, members[name])
        if not manifest_written:
            add(MANIFEST, manifest if isinstance(manifest, bytes) else _json(manifest))
    for name, bits in sorted((flags or {}).items()):
        _set_flag_bits(path, name, bits)
    return path


def _set_flag_bits(path, name, bits):
    """Set flag bits of one member in the zip's central directory (the list at the end of the
    file that readers go by). The zipfile module will not write a member marked as encrypted,
    so the two bytes are changed in the finished file."""
    with open(path, "rb") as handle:
        data = bytearray(handle.read())
    encoded = name.encode("utf-8")
    position = data.find(b"PK\x01\x02")
    while position != -1:
        name_length = int.from_bytes(data[position + 28:position + 30], "little")
        if bytes(data[position + 46:position + 46 + name_length]) == encoded:
            flags = int.from_bytes(data[position + 8:position + 10], "little") | bits
            data[position + 8:position + 10] = flags.to_bytes(2, "little")
        position = data.find(b"PK\x01\x02", position + 46)
    with open(path, "wb") as handle:
        handle.write(bytes(data))


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def entry(manifest, name):
    """The manifest's entry for the member `name`."""
    for item in manifest["files"]:
        if item["path"] == name:
            return item
    raise KeyError(name)


def set_member(manifest, members, name, data, listed=True):
    """Put `data` in the zip as `name`; with `listed` the manifest records its size and SHA-256."""
    members[name] = data
    if not listed:
        return
    for item in manifest["files"]:
        if item["path"] == name:
            item.update({"size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            return
    manifest["files"].append({"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                              "mtime_ns": "1930316400000000000"})
