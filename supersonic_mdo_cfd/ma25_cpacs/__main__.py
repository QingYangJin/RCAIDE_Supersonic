"""Versioned conversion layer for the Ma25 CPACS project extension."""

import argparse
from copy import deepcopy
from importlib.resources import files
import json
from pathlib import Path, PurePosixPath
import shutil
from tempfile import TemporaryDirectory

from lxml import etree

V1 = "urn:ma25:toolspecific:1.0"
V2 = "urn:ma25:toolspecific:2.0"
XSI = "{http://www.w3.org/2001/XMLSchema-instance}"
GEOMETRY_ID = "ma25-exterior"
CURRENT_LOAD = "wing-primary-reference"
MODAL_LOAD = "legacy-t1-t4"
SCHEMAS = Path(__file__).with_name("schemas")
BASE_SCHEMAS = (
    "cpacs_schema.xsd",
    "cpacs_exchange_v1.xsd",
    "cpacs_exchange_validation.xsd",
    "suave_toolspecific_v1.xsd",
    "cpacs_suave_validation.xsd",
)


def tag(name):
    return f"{{{V2}}}{name}"


def child(parent, name, **attrs):
    return etree.SubElement(parent, tag(name), **attrs)


def refs(parent, name, *roles, **attrs):
    group = child(parent, name, **attrs)
    for role in roles:
        child(group, "resourceRef").text = role
    return group


def copied(source, parent):
    target = etree.SubElement(parent, tag(etree.QName(source).localname), **dict(source.attrib))
    target.text = source.text
    for element in source:
        copied(element, target)
    return target


def read_tree(path):
    parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False, no_network=True)
    return etree.parse(str(path), parser)


def project_node(tree, namespace):
    nodes = tree.findall(f"./toolspecific/tool/{{{namespace}}}ma25Project")
    if len(nodes) != 1:
        raise ValueError(f"Expected one Ma25 project extension in {namespace}")
    return nodes[0]


def model_node(tree, project):
    models = tree.xpath("./vehicles/aircraft/model[@uID=$uid]", uid=project.get("modelUID"))
    if len(models) != 1:
        raise ValueError("Ma25 project modelUID must identify one standard CPACS model")
    return models[0]


def convert_v1(tree):
    old = project_node(tree, V1)
    model = model_node(tree, old)
    n = {"m": V1}
    config = old.find("m:configuration", n)
    layout = old.find("m:layout", n)
    balance = layout.find("m:massBalance", n)
    bay = layout.find("m:cargoBay", n)
    old_tanks = layout.find("m:fuelTanks", n)
    tanks = old_tanks.findall("m:tank", n)
    tool = old.getparent()
    tool.find("version").text = "2.0"
    tool.remove(old)
    project = etree.SubElement(tool, tag("ma25Project"), nsmap={"ma25": V2},
                               modelUID=model.get("uID"), schemaVersion="2.0")
    child(project, "configuration", layout=config.get("layout"), sourceDate=config.get("date"))

    geometry = child(project, "geometry", id=GEOMETRY_ID)
    representations = child(geometry, "representations")
    child(representations, "cpacsSections", **{
        name: config.findtext(f"m:{name}", namespaces=n)
        for name in ("sourceTipChord_m", "exportTipChord_m", "nativeAirfoilAnalysisGrid")
    })
    child(representations, "taggedExterior", resourceRef="taggedExterior",
          sha256=config.get("exteriorGeometrySHA256"))
    child(geometry, "reference", area_m2=config.findtext("m:referenceArea_m2", namespaces=n),
          chord_m=config.findtext("m:layoutReferenceChord_m", namespaces=n),
          span_m=config.findtext("m:layoutReferenceSpan_m", namespaces=n))
    copied(old.find("m:parametricModel", n), geometry)
    arrangement = child(geometry, "arrangement")
    cargo = copied(bay, arrangement)
    del cargo.attrib["payload_kg"]
    tank_geometry = child(arrangement, "fuelTankGeometry", fillFraction=old_tanks.get("fillFraction"))
    component_uid = {item.findtext("name"): item.get("uID")
                     for item in model.xpath("./fuselages/fuselage | ./wings/wing")}
    for tank in tanks:
        child(tank_geometry, "tank", id=tank.get("tag"), hostUID=component_uid[tank.get("host")],
              volume_m3=tank.get("volume_m3"), cgX_m=tank.get("cgX_m"))
    copied(layout.find("m:landingGear", n), arrangement)
    refs(geometry, "inputs", "selectedGeometryParameters", "baseParametricGeometry",
         "mainWingAirfoil", "wingPrimaryLayout")

    old_aero = old.find("m:aerodynamics", n)
    if old_aero.get("sourceGeometrySHA256") != config.get("exteriorGeometrySHA256"):
        raise ValueError("The v1 aerodynamic data references another exterior geometry")
    aero = child(project, "aerodynamics", geometryRef=GEOMETRY_ID, solver=old_aero.get("solver"),
                 solverVersion=old_aero.get("solverVersion"))
    for name in ("reference", "representativeCases", "eulerDragScope"):
        copied(old_aero.find(f"m:{name}", n), aero)
    refs(aero, "analysisResources", "cfdCaseStatus", "cruiseGridComparison", "cruiseCFDSettings")
    stability = child(aero, "stabilityAndControl")
    refs(stability, "derivativesAndForcedMotion", "steadyDerivatives", "forcedMotionHarmonics")
    refs(stability, "conditionalModes", "conditionalModalModel", "conditionalModalResults",
         loadCaseRef=MODAL_LOAD)

    mass = child(project, "mass", referenceLoadCaseRef=CURRENT_LOAD)
    standard_mass = model.find("analyses/massBreakdown")
    design = child(mass, "designMasses", mtom_kg=balance.get("mtow_kg"))
    oem = standard_mass.findtext("mOEM/massDescription/mass")
    if oem is not None:
        design.set("oem_kg", oem)
    capacities = child(mass, "tankCapacities")
    for tank in tanks:
        child(capacities, "tank", tankRef=tank.get("tag"), capacity_kg=tank.get("capacity_kg"))
    loads = child(mass, "loadCases")
    current = child(loads, "loadCase", id=CURRENT_LOAD, status="reference",
                    total_kg=balance.get("mass_kg"), fuel_kg=balance.get("fuel_kg"),
                    payload_kg=bay.get("payload_kg"), cgX_m=balance.get("cgX_m"),
                    inertiaStatus="unavailable")
    for tank in tanks:
        child(current, "tankLoad", tankRef=tank.get("tag"), load_kg=tank.get("load_kg"))
    legacy = child(loads, "loadCase", id=MODAL_LOAD, status="source-only", inertiaStatus="source-dependent")
    child(legacy, "description").text = old.findtext("m:stabilityAndControl/m:modalLoading", namespaces=n)
    refs(mass, "inputs", "fuelCapacityVerification")

    propulsion = child(project, "propulsion")
    child(propulsion, "installation", status="unmodeled")
    mission = old.find("m:missionPerformance", n)
    refs(propulsion, "missionScreening", "missionScreening", "missionPhaseResults",
         status=mission.get("status"), basis=mission.text)
    copied(old.find("m:resources", n), project)

    # CPACS 3.4 massBreakdown requires all four design masses. The source
    # contains placeholders for some of them. Publish the available values
    # in the project mass interface until the full standard block is defined.
    analyses = standard_mass.getparent()
    analyses.remove(standard_mass)
    if len(analyses) == 0:
        model.remove(analyses)

    for dummy in tree.xpath("./vehicles/engines/engine[@uID='Engine_fuel'][count(*)=1][name='fuel']"):
        if not tree.xpath(".//*[text()='Engine_fuel']"):
            engines = dummy.getparent()
            engines.remove(dummy)
            for mapping in tree.xpath("./toolspecific/tool//*[local-name()='componentMapping'][@cpacsUID=$uid]",
                                      uid=dummy.get("uID")):
                mapping.getparent().remove(mapping)
            if len(engines) == 0:
                engines.getparent().remove(engines)
    root = tree.getroot()
    locations = root.get(XSI + "schemaLocation", "").split()
    pairs = dict(zip(locations[::2], locations[1::2], strict=True))
    pairs.pop(V1, None)
    pairs[V2] = "schemas/ma25_toolspecific_v2.xsd"
    root.set(XSI + "schemaLocation", " ".join(f"{key} {value}" for key, value in pairs.items()))
    root.set(XSI + "noNamespaceSchemaLocation", "schemas/ma25_validation.xsd")
    return project


def write_schemas(directory):
    directory.mkdir()
    stock = files("cpacs_exchange").joinpath("schemas")
    for name in BASE_SCHEMAS:
        (directory / name).write_bytes(stock.joinpath(name).read_bytes())
    for name in ("ma25_validation.xsd", "ma25_toolspecific_v2.xsd"):
        shutil.copyfile(SCHEMAS / name, directory / name)


def validate(tree, schema_file):
    etree.XMLSchema(etree.parse(str(schema_file))).assertValid(tree)


def write(tree, path):
    tree.write(str(path), encoding="UTF-8", xml_declaration=True, pretty_print=True)


def geometry_projection(tree):
    projection = deepcopy(tree)
    extension = project_node(projection, V2)
    tool = extension.getparent()
    tool.getparent().remove(tool)
    root = projection.getroot()
    root.set(XSI + "noNamespaceSchemaLocation", "schemas/cpacs_schema.xsd")
    locations = root.get(XSI + "schemaLocation").split()
    pairs = dict(zip(locations[::2], locations[1::2], strict=True))
    pairs.pop(V2)
    root.set(XSI + "schemaLocation", " ".join(f"{key} {value}" for key, value in pairs.items()))
    return projection


def copy_resources(project, source_root, target_root):
    for item in project.findall(f"{tag('resources')}/{tag('file')}"):
        path = PurePosixPath(item.get("path"))
        if path.is_absolute() or ".." in path.parts or path.parts[:1] != ("resources",):
            raise ValueError(f"Invalid project resource path: {path}")
        source = source_root.joinpath(*path.parts).resolve()
        if not source.is_relative_to(source_root):
            raise ValueError(f"Resource points outside the source directory: {path}")
        target = target_root.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def upgrade(source, output):
    if output.exists():
        raise FileExistsError(f"Choose a new output directory: {output}")
    tree = read_tree(source)
    project = convert_v1(tree)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="ma25-cpacs-", dir=output.parent) as work:
        staged = Path(work) / "bundle"
        staged.mkdir()
        write_schemas(staged / "schemas")
        validate(tree, staged / "schemas/ma25_validation.xsd")
        write(tree, staged / "Ma25.xml")
        validate(read_tree(staged / "Ma25.xml"), staged / "schemas/ma25_validation.xsd")
        geometry = geometry_projection(tree)
        validate(geometry, staged / "schemas/cpacs_exchange_validation.xsd")
        write(geometry, staged / "Ma25.geometry.xml")
        copy_resources(project, source.parent, staged)
        staged.rename(output)
    return output / "Ma25.xml"


def load_project(path):
    tree = read_tree(path)
    validate(tree, path.parent / "schemas/ma25_validation.xsd")
    project = project_node(tree, V2)
    model_node(tree, project)
    return tree, project


def inspect(path):
    _, project = load_project(path)
    configuration = project.find(tag("configuration"))
    mass = project.find(tag("mass"))
    return {
        "modelUID": project.get("modelUID"),
        "schemaVersion": project.get("schemaVersion"),
        "layout": configuration.get("layout"),
        "interfaces": ["geometry", "aerodynamics", "mass", "propulsion"],
        "referenceLoadCase": mass.get("referenceLoadCaseRef"),
        "resources": len(project.findall(f"{tag('resources')}/{tag('file')}")),
    }


def import_aircraft(path, output):
    from cpacs_exchange import load_vehicle, save_aircraft

    tree, project = load_project(path)
    with TemporaryDirectory(prefix="ma25-cpacs-import-") as work:
        geometry = Path(work) / "Ma25.geometry.xml"
        write(geometry_projection(tree), geometry)
        result = load_vehicle(geometry, "rcaide", model_uid=project.get("modelUID"))
        mass = project.find(tag("mass"))
        selected = next(case for case in mass.findall(f"{tag('loadCases')}/{tag('loadCase')}")
                        if case.get("id") == mass.get("referenceLoadCaseRef"))
        properties = result.vehicle.mass_properties
        for attribute, source in (("takeoff", "total_kg"), ("fuel", "fuel_kg"), ("payload", "payload_kg")):
            if selected.get(source) is not None:
                setattr(properties, attribute, float(selected.get(source)))
        design = mass.find(tag("designMasses"))
        properties.max_takeoff = float(design.get("mtom_kg"))
        if design.get("oem_kg") is not None:
            properties.operating_empty = float(design.get("oem_kg"))
        for axis, name in enumerate(("cgX_m", "cgY_m", "cgZ_m")):
            if selected.get(name) is not None:
                properties.center_of_gravity[0][axis] = float(selected.get(name))
        output.parent.mkdir(parents=True, exist_ok=True)
        saved = save_aircraft(result.vehicle, output, platform="rcaide")
        return {"output_path": saved.output_path, "sidecar_path": saved.sidecar_path,
                "referenceLoadCase": selected.get("id")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("upgrade", "write a Ma25 v2 bundle from a Ma25 v1 project XML"),
        ("inspect", "read the Ma25 v2 interface summary"),
        ("import-aircraft", "export a Ma25 v2 project as RCAIDE JSON"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("source", type=Path)
        if name != "inspect":
            command.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    source = args.source.resolve()
    if args.command == "upgrade":
        result = {"xml": str(upgrade(source, args.output.resolve()))}
    elif args.command == "inspect":
        result = inspect(source)
    else:
        result = import_aircraft(source, args.output.resolve())
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
