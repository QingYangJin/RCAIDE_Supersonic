"""VORLAX sandwich-panel pressure force and estimated turbulent skin friction."""

import csv
import math
from pathlib import Path
import subprocess

import numpy as np

from ma25_mvp.aero import analyze_forebody, panel_pressure_ratio
from ma25_mvp.wing import Flow

from .model import ROOT


VORLAX = ROOT / "tools/vorlax2024d-distribution/VORLAX2024d.exe"
MAX_CHORDWISE_PANELS = 64


def _card(*values):
    return "".join(f"{value:10.5f}" for value in values)


def _ordinates(values):
    return [_card(value) for value in values]


def wing_sections(design):
    wing = design.wing
    exposed_y = design.junction.wing_root_y_m
    stations = np.asarray(wing.leading)
    leading = np.vstack((wing.section(exposed_y), stations[1:]))
    chord = np.r_[np.interp(exposed_y, stations[:, 1], wing.chords), wing.chords[1:]]
    x = np.linspace(0., 1., 41)
    upper, lower = design.airfoil.ordinates(x)
    radii = np.array([0.5 * design.airfoil.upper[0]**2, 0.5 * design.airfoil.lower[0]**2])
    return leading, chord, x, upper, lower, radii


def sandwich_deck(sections, reference, grid, angles, mach=3.5):
    leading, chord, x, upper, lower, radii = sections
    span, stream = grid
    if stream > MAX_CHORDWISE_PANELS:
        raise ValueError(
            f"VORLAX 2024d corrupts section slopes above {MAX_CHORDWISE_PANELS} chordwise panels"
        )
    segment_count = len(chord) - 1
    counts = np.full(segment_count, 2, dtype=int)
    if span < counts.sum():
        raise ValueError("VORLAX span grid has fewer than two strips per panel")
    spacing = np.diff(leading[:, 1])
    for _ in range(span - counts.sum()):
        counts[np.argmax(spacing / counts)] += 1
    sref, cref, bref, origin = reference
    lines = [
        "Ma35 symmetric wing sandwich",
        # LAX=0 clusters the chordwise lattice at the CST nose; LAY=1 keeps linear span spacing.
        _card(0., 0., 1., .2, 0., 0., 0., 399.),
        f"01        {mach:.8g}",
        f"{len(angles):02d}        " + " ".join(map(str, angles)),
        _card(0., 0., 0., 0., 0., 1.),
        f"{2 * segment_count:02d}        " + _card(sref, cref, origin[0], origin[2], bref),
    ]
    upper = np.broadcast_to(upper, (len(chord), len(x)))
    lower = np.broadcast_to(lower, upper.shape)
    radii = np.broadcast_to(np.asarray(radii).reshape(2, -1), (2, len(chord)))
    offset = np.max(upper - lower, axis=1) / 3.
    for side, surface, radius in ((1, upper, radii[0]), (-1, lower, radii[1])):
        for index in range(segment_count):
            for station in (index, index + 1):
                position = leading[station]
                c = chord[station]
                lines.append(_card(position[0], position[1],
                                   position[2] + side * offset[station] * c, c))
            lines.extend([_card(counts[index], stream, 0., 0.),
                          "0.0       0.0       " + f"{side:2d}        {len(x):02d}        "
                          "2.0       0.0       0.0"])
            lines.extend(_ordinates(100. * x))
            for station in (index, index + 1):
                lines.append(_card(100. * radius[station]))
                lines.extend(_ordinates(100. * (surface[station] - side * offset[station])))
    lines.append(_card(0., 0., 0.))
    return "\n".join(lines) + "\n"


def _csv_rows(text, mach, angles):
    reader = csv.reader(text.splitlines())
    columns = next((row for row in reader if row and row[0].strip() == "*MACH"), None)
    if columns is None:
        raise ValueError("VORLAX output is missing the integrated pressure coefficient header")
    indexes = {name.strip(): index for index, name in enumerate(columns) if name.strip()}
    solutions = {}
    for row in reader:
        if not row or len(row) != len(columns):
            continue
        try:
            row_mach = float(row[indexes["*MACH"]])
            alpha = float(row[indexes["ALFA"]])
        except ValueError:
            continue
        if abs(row_mach - mach) > 1e-5 or alpha not in angles:
            continue
        loads = [float(row[indexes[name]]) for name in ("CL", "CD", "CPM")]
        if alpha in solutions or not np.isfinite(loads).all():
            raise ValueError(f"Duplicate or nonfinite VORLAX force row at alpha={alpha}")
        solutions[alpha] = dict(zip(("cl", "cd_pressure", "cm"), loads))
    if set(solutions) != set(angles):
        raise ValueError(f"VORLAX load rows missing for {set(angles) - set(solutions)}")
    return [dict(alpha=alpha, **solutions[alpha]) for alpha in angles]


def vorlax(sections, reference, grid, angles, directory, mach=3.5):
    if not VORLAX.is_file():
        raise FileNotFoundError(VORLAX)
    directory.mkdir(parents=True, exist_ok=True)
    deck = sandwich_deck(sections, reference, grid, angles, mach)
    (directory / "wing.inp").write_text(deck, encoding="ascii")
    completed = subprocess.run([VORLAX], input=deck, text=True, encoding="ascii",
                               errors="replace", capture_output=True, cwd=directory,
                               creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    (directory / "stdout.csv").write_text(completed.stdout, encoding="ascii")
    (directory / "stderr.txt").write_text(completed.stderr, encoding="ascii")
    if completed.returncode:
        raise ValueError(f"VORLAX exit {completed.returncode}, logs in {directory}")
    log = (directory / "VORLAX.LOG").read_text(encoding="ascii", errors="replace")
    if "NORMAL TERMINATION" not in log or "FAILED TO CONVERGE" in log.upper():
        raise ValueError(f"VORLAX did not converge, logs in {directory}")
    return _csv_rows(completed.stdout, mach, angles)


def _skin_cf(flow, length):
    viscosity = 1.458e-6 * flow.temperature_k**1.5 / (flow.temperature_k + 110.4)
    reynolds = flow.density_kg_m3 * flow.speed_m_s * np.asarray(length) / viscosity
    return 0.455 / (np.log10(np.maximum(reynolds, 1e5))**2.58 *
                    (1. + 0.144 * flow.mach**2)**0.65)


def _wing_friction(design, flow, sref):
    leading, chords, _, _, _, _ = wing_sections(design)
    root_airfoil_upper, root_airfoil_lower = design.airfoil.ordinates(np.linspace(0., 1., 101))
    xs = np.linspace(0., 1., 101)
    arclength = sum(np.hypot(np.diff(xs), np.diff(surface)).sum()
                    for surface in (root_airfoil_upper, root_airfoil_lower))
    midpoints = (np.arange(32) + .5) / 32
    chords_by_strip = chords[:-1, None] * (1. - midpoints) + chords[1:, None] * midpoints
    widths = np.hypot(*np.diff(leading[:, 1:], axis=0).T) / 32.
    area = 2. * arclength * chords_by_strip * widths[:, None]
    return float(np.sum(_skin_cf(flow, chords_by_strip) * area) / sref)


def high_speed(design, forebody, grid, angles, directory):
    reference = design.reference
    wing = vorlax(wing_sections(design), (reference.area_m2, reference.chord_m,
                  design.wing.bref, reference.cg_m), grid, angles, directory)
    records = []
    for wing_load in wing:
        alpha = wing_load["alpha"]
        flow = Flow(3.5, alpha)
        front = analyze_forebody(forebody, flow, reference)
        if front.status != "MODELED_PRESSURE_ONLY":
            raise ValueError(front.reason)
        if wing_load["cd_pressure"] <= 0:
            raise ValueError(f"Nonpositive VORLAX pressure drag at alpha={alpha}")
        wet_area = forebody.areas[forebody.regions != "base"].sum()
        forebody_friction = float(_skin_cf(flow, design.forebody.length) * wet_area
                                  / reference.area_m2)
        wing_friction = _wing_friction(design, flow, reference.area_m2)
        cl = front.cl + wing_load["cl"]
        cd = front.cd + wing_load["cd_pressure"] + forebody_friction + wing_friction
        if cd <= 0 or not np.isfinite([cl, cd]).all():
            raise ValueError(f"Invalid combined aerodynamic coefficients at alpha={alpha}")
        records.append(dict(alpha=alpha, cl=cl, cd=cd, ld=cl / cd,
                            forebody_cl=front.cl, forebody_cd_pressure=front.cd,
                            wing_cl=wing_load["cl"], wing_cd_pressure=wing_load["cd_pressure"],
                            forebody_cd_friction=forebody_friction, wing_cd_friction=wing_friction,
                            forebody_cm=front.cm, wing_cm=wing_load["cm"]))
    return records


def diamond_benchmark(directory, grids):
    mach = 3.5
    angle = math.atan(.04)
    pressure_jump = (panel_pressure_ratio(mach, angle) - panel_pressure_ratio(mach, -angle))
    cd_reference = (2. / (1.4 * mach**2)) * math.tan(angle) * pressure_jump
    x = np.array([0., .25, .5, .75, 1.])
    top = .04 * np.minimum(x, 1. - x)
    sections = (np.array([[0., 0., 0.], [0., 25., 0.]]), np.ones(2),
                x, top, -top, np.zeros(2))
    out = {}
    for label, grid in grids.items():
        row = vorlax(sections, (50., 1., 50., (0., 0., 0.)), grid, (0,), directory / label)[0]
        error = abs(row["cd_pressure"] - cd_reference)
        out[label] = {**row, "cd_reference": cd_reference, "abs_error": error,
                      "pass": row["cd_pressure"] > 0 and
                      error <= max(.001, .15 * abs(cd_reference))}
    return out
