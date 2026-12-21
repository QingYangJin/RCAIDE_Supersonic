"""CPACS document loading and validation for the XML editor."""

import os
from functools import lru_cache
from pathlib import Path
import tempfile

from lxml import etree


MODULE_ROOT = Path(__file__).resolve().parents[1]
PORTABLE_ROOT = MODULE_ROOT.parent
BASELINE = PORTABLE_ROOT / "examples" if (PORTABLE_ROOT / "schemas").is_dir() else (
    MODULE_ROOT.parents[1] / "Projects" / "CodexFiles" / "WF_Reset_20261013"
    / "Ma35v3_CPACS_20261120" / "strict")
UID_TYPES = {
    "airfoilUID": {"wingAirfoil"},
    "cargoContainerElementUID": {"cargoContainerElement"},
    "curveProfileUID": {"curveProfile"},
    "engineUID": {"engine"},
    "fromElementUID": {"element"},
    "toElementUID": {"element"},
    "referenceSectionUID": {"section"},
}


def parse(path):
    parser = etree.XMLParser(no_network=True, resolve_entities=False, load_dtd=False)
    tree = etree.parse(str(path), parser)
    if tree.docinfo.doctype:
        raise ValueError("CPACS files with a DOCTYPE are unsupported.")
    if tree.getroot().tag != "cpacs":
        raise ValueError("Expected a CPACS root element.")
    return tree


def validation_errors(tree):
    root = tree.getroot()
    versions = root.xpath("./header/versionInfos/versionInfo/cpacsVersion/text()")
    version = (versions[-1] if versions else root.findtext("./header/cpacsVersion", "")).strip()
    if version not in ("3.4", "3.5"):
        return [(root.find("header"), f"CPACS {version or '(unspecified)'} has no configured XSD.")]
    schema = schema_for(version)
    errors = []
    if not schema.validate(tree):
        namespaces = {key: value for key, value in root.nsmap.items() if key}
        for entry in schema.error_log:
            try:
                matches = tree.xpath(entry.path, namespaces=namespaces) if entry.path else []
            except etree.XPathEvalError:
                matches = []
            node = matches[0] if matches and isinstance(matches[0], etree._Element) else root
            errors.append((node, entry.message))
    uids = {}
    for node in root.iter(etree.Element):
        if "uID" in node.attrib:
            uid = node.get("uID")
            if uid in uids:
                errors.append((node, f"Duplicate uID: {uid}"))
            uids[uid] = node
    for node in root.iter(etree.Element):
        if node.tag.endswith("UID") and node.text and node.text.strip():
            uid = node.text.strip()
            target = uids.get(uid)
            if target is None:
                errors.append((node, f"Unresolved {node.tag}: {uid}"))
            elif node.tag in UID_TYPES and target.tag not in UID_TYPES[node.tag]:
                errors.append((node, f"{node.tag} refers to {target.tag}: {uid}"))
    return errors


@lru_cache(maxsize=2)
def schema_for(version):
    variable = "MA25_CPACS_XSD" if version == "3.5" else "MA25_CPACS_XSD_34"
    filename = f"cpacs_schema_{version}.xsd"
    packaged = PORTABLE_ROOT / "schemas" / filename
    if version == "3.4":
        extension_schema = packaged.parent / "cpacs34" / "cpacs_exchange_validation.xsd"
        if extension_schema.is_file():
            packaged = extension_schema
    path = os.environ.get(variable) or (packaged if packaged.is_file() else BASELINE / filename)
    return etree.XMLSchema(etree.parse(str(path), etree.XMLParser(no_network=True)))


def write(tree, path):
    tree.write(str(path), encoding="UTF-8", xml_declaration=True)


def write_atomic(tree, path):
    fd, name = tempfile.mkstemp(prefix=".cpacs-", suffix=".xml", dir=path.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        write(tree, tmp)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
