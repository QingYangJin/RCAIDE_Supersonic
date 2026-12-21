"""Build component meshes in the isolated TiGL/TIXI runtime."""

import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from tigl3.tigl3wrapper import Tigl3
from tixi3.tixi3wrapper import Tixi3


def build(xml, model_uid, output):
    root = ET.parse(xml).getroot()
    model = next(node for node in root.findall("./vehicles/aircraft/model")
                 if node.get("uID") == model_uid)
    components = []
    for xpath in ("./fuselages/fuselage", "./wings/wing", "./engines/engine"):
        components.extend((node.attrib["uID"], node.tag) for node in model.findall(xpath))

    tixi = Tixi3()
    tigl = Tigl3()
    tixi.open(str(xml))
    try:
        tigl.open(tixi, model_uid)
        try:
            records = []
            for index, (uid, kind) in enumerate(components):
                record = {"uid": uid, "kind": kind}
                target = output / f"{index}.stl"
                try:
                    # The generic exporter includes CPACS component symmetry.
                    tigl.exportComponent(uid, str(target), 0.02)
                    if not target.is_file() or target.stat().st_size <= 84:
                        raise ValueError("TiGL returned an empty mesh")
                    record["mesh"] = target.name
                except Exception as error:
                    record["error"] = str(error)
                records.append(record)
            result = {"version": tigl.getVersion(), "components": records}
        finally:
            tigl.close()
    finally:
        tixi.close()
    (output / "result.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xml", type=Path)
    parser.add_argument("model_uid")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.xml, args.model_uid, args.output)
