"""P5 A-line public-reference calibration audit for the v0.3 anchors.

Reads validation/p4_anchors_v03.json, p3_anchors.json and the S4_07/X093 point doc;
writes validation/p5_a_calibration.json. No model file is modified.
"""
import json, math
from pathlib import Path

ROOT = Path('D:/RCAIDE/research/fsaf_aircraft_metaopt/transport')
VAL = ROOT/'validation'
G = 9.80665


def rd(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


SOURCES = [
 {'id':'B737_ACAP','title':'Boeing 737NG Airplane Characteristics for Airport Planning (Rev C)','url':'https://www.boeing.com/content/dam/boeing/v2/airports/acaps/737NG_REV_C.pdf','used':'737-800 weight definitions (MTOW, MZFW, OEW), airport-planning context'},
 {'id':'BOEING_737NG','title':'Boeing 737 Next Generation technical specifications','url':'https://www.boeing.com/commercial/737ng','used':'737-800 MTOW 79,010 kg (174,200 lb)'},
 {'id':'SKYBRARY_B738','title':'SKYbrary Boeing 737-800','url':'https://skybrary.aero/aircraft/b738','used':'737-800 wing span 34.32 m, length 39.50 m, 2 x CFM56-7B (117 kN)'},
 {'id':'SKYTAMER_777ER','title':'Boeing 777-200ER photos and specifications','url':'https://www.skytamer.com/Boeing_777-200ER.html','used':'777-200ER OEW 138,100 kg, MTOW 297,550 kg, MLW 213,180 kg'},
 {'id':'AVSTREAM_777','title':'Boeing 777-200/200ER','url':'https://aviationstream.com/aircraft/boeing-commercial-airplanes/boeing-777-200-200er/','used':'777-200ER wing area 427.8 m2'},
 {'id':'WIKI_777','title':'Boeing 777 (Wikipedia infobox)','url':'https://en.wikipedia.org/wiki/Boeing_777','used':'777-200ER MZFW 208,652 kg, span 60.93 m (commonly quoted infobox values)'},
 {'id':'AIRLINERS_744','title':'Boeing 747-400 aircraft data','url':'https://www.airliners.net/aircraft-data/boeing-747-400/100','used':'747-400 span 64.44 m, wing area 541.2 m2'},
 {'id':'AC_744_SPEC','title':'747-400 series specifications (Aircraft Commerce, Issue 51)','url':'https://www.aircraft-commerce.com/wp-content/uploads/aircraft-commerce-docs/Aircraft%20guides/747-400/ISSUE%2051-747-400%20SPECS.pdf','used':'747-400 MTOW 800,000/875,000/910,000 lb; MZFW 535,000/542,500/555,000 lb options; OEW 380,000-407,107 lb'},
 {'id':'WIKI_744','title':'Boeing 747-400 (Wikipedia infobox)','url':'https://en.wikipedia.org/wiki/Boeing_747-400','used':'747-400 OEW 183,380 kg, MTOW 396,890 kg, MZFW 276,691 kg (commonly quoted); 4 x CF6-80C2B5F class 62,000 lbf engines'},
 {'id':'ERAU_TAIL','title':'Aircraft Stability & Control - Introduction to Aerospace Flight Vehicles (Leishman)','url':'https://eaglepubs.erau.edu/introductiontoaerospaceflightvehicles/chapter/aircraft-stability-control/','used':'typical class table of horizontal/vertical tail volume coefficients'},
 {'id':'DLR_TAIL','title':'Global Aero-Structural Design Optimization of More Flexible Wings for Commercial Aircraft (Wunderlich et al., 2021)','url':'https://elib.dlr.de/147835/1/Global_Aero-Structural_Design_Optimization_of_More_Flexible_Wings_for_Commercial_Aircraft_2021_Wunderlich_preprint.pdf','used':'a published commercial-aircraft design with cHTP 0.7222, cVTP 0.0648'},
 {'id':'HH_TAIL','title':'Empennage Statistics and Sizing Methods for Dorsal Fins (Barua, 2013)','url':'https://www.fzt.haw-hamburg.de/pers/Scholz/Aero/AERO_TN_TailSizing_13-04-15.pdf','used':'suggested horizontal/vertical tail volume coefficient ranges'},
 {'id':'CFM56_WIKI','title':'CFM International CFM56 (Wikipedia)','url':'https://en.wikipedia.org/wiki/CFM_International_CFM56','used':'CFM56-7B family takeoff thrust 19,500-27,300 lbf, bypass ratio 5.1-5.5'},
 {'id':'CFM56_7B26','title':'Boeing 737-800 explained: history, use, and specs','url':'https://readyfortakeoffbook.com/blogs/aircraft-type/boeing-737-800','used':'CFM56-7B26 bypass ratio ~5.3, overall pressure ratio ~32.8'},
 {'id':'ECFR_25121','title':'14 CFR 25.121 - Climb: One-engine-inoperative (eCFR)','url':'https://www.ecfr.gov/current/title-14/chapter-I/subchapter-C/part-25/subpart-B/subject-group-ECFR14f0e2fcc647a42/section-25.121','used':'1.2% steady climb gradient for two-engine aeroplanes (used as basis for the 2.4% AEO research floor in the climb rule)'},
 {'id':'FLTOPS','title':'Aircraft Commerce FLTOPS 2023: widebody values','url':'https://www.aircraft-commerce.com/wp-content/uploads/aircraft-commerce-docs/General%20Articles/2023/145_FLTOPS.pdf','used':'777-200ER MTOW 632,500 lb cross-check'},

 {'id':'P4_ANCHORS_V03','title':'validation/p4_anchors_v03.json (this repo)','url':'validation/p4_anchors_v03.json','used':'v0.3 three-scale anchor outputs'},
 {'id':'CAL_V02_OFFICIAL','title':'validation/calibration_v02_official.json (this repo)','url':'validation/calibration_v02_official.json','used':'official 737-800 model areas, throttle and fuel; OEW 41,413 kg'},
]

PUBLIC = {
  '737-800': {'mtow_kg': 79016.0, 'mzfw_kg': 62731.0, 'oew_kg': 41413.0, 'oew_public_directory_kg': 41145.0,
              'wing_area_m2': 127.561969392, 'span_m': 34.32, 'engine_count': 2, 'engine_class': 'CFM56-7B (CFM56-7B26, 26,300 lbf)',
              'engine_thrust_each_kN': 117.0, 'sources': ['B737_ACAP','BOEING_737NG','SKYBRARY_B738','CAL_V02_OFFICIAL'],
              'note': 'MTOW/MZFW from Boeing ACAP / calibration.py anchor; OEW 41,413 kg is the fixed value of the official RCAIDE 737-800 baseline (used for residual); a public aircraft directory listing quotes 41,145 kg; area is the RCAIDE official model area 127.562 m2.'},
  '777-200ER': {'mtow_kg': 297550.0, 'mzfw_kg': 208652.0, 'oew_kg': 138100.0, 'wing_area_m2': 427.8, 'span_m': 60.93,
                'engine_count': 2, 'engine_class': 'GE90-94B 94,000 lbf class', 'engine_thrust_each_kN': 418.0,
                'sources': ['SKYTAMER_777ER','AVSTREAM_777','WIKI_777','FLTOPS'],
                'note': 'MTOW 297,550 kg and OEW 138,100 kg from skytamer snippet; MZFW 208,652 kg from the commonly quoted Wikipedia infobox; wing area 427.8 m2 from aviationstream.'},
  '747-400': {'mtow_kg': 396890.0, 'mzfw_kg': 276691.0, 'mzfw_alt_low_kg': 242672.0, 'oew_kg': 183380.0,
              'oew_range_kg': [172365.0, 184662.0], 'wing_area_m2': 541.2, 'span_m': 64.44, 'engine_count': 4,
              'engine_class': 'CF6-80C2B5F 62,000 lbf class', 'engine_thrust_each_kN': 276.0,
              'sources': ['AIRLINERS_744','AC_744_SPEC','WIKI_744'],
              'note': '747 only a scale reference. Sources disagree by option: Aircraft Commerce lists MTOW 800/875/910 klb, MZFW 535/542.5/555 klb, OEW 380-407.1 klb; the commonly quoted Wikipedia values (396,890 kg MTOW, 276,691 kg MZFW, 183,380 kg OEW) are used for residuals; the AC low MZFW (242,672 kg) is reported separately.'},
}


def main():
    anchors = rd(VAL / 'p4_anchors_v03.json')
    anc = [{'anchor': a['anchor'], 'x1': a['x1'], 'x15': a['x15'], 'mass_kg': a['mass_kg'], 'oew_kg': a['oew_kg'],
            'area_m2': a['area_m2'], 'span_m': a['span_m'], 'engine_N': a['engine_N'],
            'throttle_max': a['throttle_max'], 'stall_ratio': a['stall_ratio'],
            'mtow_limit_kg': a['mtow_limit_kg'], 'mzfw_limit_kg': a['mzfw_limit_kg'],
            'mtow_margin_kg': a['mtow_margin_kg'], 'mzfw_margin_kg': a['mzfw_margin_kg'],
            'capacity_kg': a['capacity_kg'], 'burn_kg': a['burn_kg'], 'fuel_kg': a['objective_fuel_kg']} for a in anchors]
    for a in anc:
        a['oew_fraction'] = a['oew_kg'] / a['mass_kg']
        a['oew_per_area_kg_m2'] = a['oew_kg'] / a['area_m2']
        a['tw_at_takeoff'] = 2.0 * a['engine_N'] / (a['mass_kg'] * G)
        a['mtow_kg_per_m2_required'] = a['mass_kg'] / a['area_m2']

    # ---- OEW residuals ----
    oew_rows = []
    for idx, ref in [(0, '737-800'), (2, '777-200ER'), (2, '747-400')]:
        a = anc[idx]; p = PUBLIC[ref]
        oew_rows.append({'anchor': a['anchor'], 'reference': ref,
                         'anchor_oew_kg': a['oew_kg'], 'ref_oew_kg': p['oew_kg'],
                         'abs_residual_kg': a['oew_kg'] - p['oew_kg'],
                         'rel_residual_pct': 100.0 * (a['oew_kg'] / p['oew_kg'] - 1.0),
                         'anchor_oew_fraction': a['oew_fraction'], 'ref_oew_fraction': p['oew_kg'] / p['mtow_kg'],
                         'fraction_ratio': a['oew_fraction'] / (p['oew_kg'] / p['mtow_kg']),
                         'anchor_oew_per_area': a['oew_per_area_kg_m2'],
                         'ref_oew_per_area': p['oew_kg'] / p['wing_area_m2'],
                         'per_area_ratio': a['oew_per_area_kg_m2'] / (p['oew_kg'] / p['wing_area_m2'])})
    oew = {'model': 'sizing.components: 7 power-law component masses, normalized near the 737 reference point (w=mass/73413, a=area/127.56); calibrated only by construction, no fleet fit',
           'anchor_rows': anc, 'residual_rows': oew_rows,
           'verdict': 'A1 OEW is 5.8% below the 737-800 official OEW (41,413 kg) although its area is 4.4% smaller and TOW 23% lower; OEW/TOW is 0.640 vs 0.524 (+22%). A3 OEW is 18.5% below the 777-200ER and 38.7% below the 747-400; OEW/TOW is 0.496 vs 0.464/0.462 (+6.9%/+7.3%). The anchors are not type replicas, so these are residuals of scale/role, not pure model error. No OEW coefficient was refitted in this pass.'}

    # ---- tail volume ----
    # anchors use X0 for the remaining variables => x17=0.90, V_V fixed 0.083 by sizing.shape
    d = rd(VAL / 'p5_a_points_s4_07_x093.json')
    official_geo = {'htail_m2': 41.02073445600001, 'vtail_m2': 34.89245973941, 'wing_area_m2': 127.561969392, 'wing_mac_m': 4.235,
                    'wing_origin_x_m': 13.61, 'htail_origin_x_m': 33.02, 'vtail_origin_x_m': 26.944,
                    'fuselage_m': 38.02, 'source_file_htail_m2': 41.49, 'source_file_wing_area_m2': 124.862,
                    'anchor1_htail_m2': 27.4406, 'anchor1_vtail_m2': 21.7057}
    lh = official_geo['htail_origin_x_m'] - official_geo['wing_origin_x_m']
    lv = official_geo['vtail_origin_x_m'] - official_geo['wing_origin_x_m']
    official_vh = official_geo['htail_m2'] * lh / (official_geo['wing_area_m2'] * official_geo['wing_mac_m'])
    official_vv = official_geo['vtail_m2'] * lv / (official_geo['wing_area_m2'] * 34.32)
    tail = {
      'model_definition': 'sizing.shape: S_H = x17 * S * MAC / (0.46*L); S_V = 0.083 * S * b / (0.41*L). Therefore V_H = x17 directly, V_V = 0.083 fixed.',
      'x17_bound': [0.65, 1.15], 'x17_default_X0': 0.90, 'vv_default': 0.083,
      'anchor_implied': {'all_anchors': {'V_H': 0.90, 'V_V': 0.083}, 'note': 'anchors set only x1 and x15 from X0; other 15 variables equal X0: x17=0.90 and V_V=0.083 by construction'},
      'public_typical': {'DLR_design': {'V_H': 0.7222, 'V_V': 0.0648},
                         'model_vs_DLR_pct': {'V_H': 100*(0.90/0.7222-1), 'V_V': 100*(0.083/0.0648-1)},
                         'ERAU_qualitative': 'the cited ERAU chapter tabulates typical tail-volume coefficients by aircraft class; 0.90 / 0.083 sit inside the usual jet-transport band; no numeric band is quoted here because the page content was not retrieved in full.'},
      'official_737_800_geometry_check': {'official_areas': official_geo, 'tail_arm_used_m': {'H': lh, 'V': lv},
           'implied_V_H': official_vh, 'implied_V_V': official_vv,
           'anchor1_implied': {'V_H': 0.90, 'V_V': 0.083},
           'anchor1_vs_official_pct': {'V_H': 100*(0.90/official_vh-1), 'V_V': 100*(0.083/official_vv-1)},
           'caveat': 'areas are those recorded by the official 737-800 run (calibration_v02_official.json); arms are origin-x differences from the RCAIDE official 737-800 source file; the file stores horizontal-tail MAC=8.0 m which is inconsistent with its chords 4.27->1.42 m, so wing MAC 4.235 m is used for V_H. Using the source-file htail 41.49 m2/wing 124.86 m2 would give V_H ~1.52 instead of ~1.47. This is a geometry cross-check, not an independent public dataset.'},
      'verdict': 'The v0.3 default (V_H=0.90, V_V=0.083) is inside the usual jet-transport design band and exceeds the single DLR reference design by ~25-28%. The official 737-800 RCAIDE geometry implies larger tail volumes (V_H ~1.47, V_V ~0.106) if origin-x arm conventions are used; the model tail areas at A1 (27.44/21.71 m2) are 33%/38% smaller than the official model (41.02/34.89 m2). No tail volume was changed here.'}

    # ---- structural limits ----
    srows = []
    for ref in ('777-200ER', '747-400'):
        p = PUBLIC[ref]
        r = p['wing_area_m2'] / 127.561969392
        pm = 79016.0 * r**1.25; pz = 62731.0 * r**1.25
        srows.append({'reference': ref, 'wing_area_m2': p['wing_area_m2'], 'area_ratio_to_737': r,
                      'mtow_actual_kg': p['mtow_kg'], 'mtow_pred_kg': pm, 'mtow_residual_pct': 100*(pm/p['mtow_kg']-1),
                      'mzfw_actual_kg': p['mzfw_kg'], 'mzfw_pred_kg': pz, 'mzfw_residual_pct': 100*(pz/p['mzfw_kg']-1),
                      'mtow_exponent_fit': math.log(p['mtow_kg']/79016.0)/math.log(r),
                      'mzfw_exponent_fit': math.log(p['mzfw_kg']/62731.0)/math.log(r)})
    # low-option 747 MZFW sensitivity
    r747 = 541.2 / 127.561969392
    low747 = 62731.0 * r747**1.25 / 242672.0 - 1.0
    alt_e = 1.10
    alt_limits = []
    for a in anc:
        lim = 79016.0 * (a['area_m2']/127.561969392)**alt_e
        alt_limits.append({'anchor': a['anchor'], 'area_m2': a['area_m2'], 'current_mtow_limit_kg': a['mtow_limit_kg'],
                           'exp110_mtow_limit_kg': lim, 'current_margin_kg': a['mtow_margin_kg'],
                           'exp110_margin_kg': lim - a['mass_kg']})
    struct = {'model': 'MTOW_limit = 79,016 * (S/127.561969)^1.25; MZFW_limit = 62,731 * same factor (calibration.structural_limits; area exponent 1.25 is a research assumption)',
              'residuals': srows, '747_low_mzfw_option_residual_pct': 100*low747,
              'fitted_exponents': {'MTOW': [srows[0]['mtow_exponent_fit'], srows[1]['mtow_exponent_fit']],
                                   'MZFW': [srows[0]['mzfw_exponent_fit'], srows[1]['mzfw_exponent_fit']]},
              'alternative_exp_1_10_anchor_limits': alt_limits,
              'verdict': 'The 1.25 area exponent is too generous at large scale: at the 777-200ER area it predicts MTOW +20.5% and MZFW +36.4% above public limits; at the 747-400 area +21.2% / +38.0%. The public data fit an area exponent ~1.10 for MTOW and ~1.01 for MZFW. With MTOW exponent 1.10 the anchor margins remain positive (A1 14.2 t, A2 13.7 t, A3 122.9 t) but A2/A3 margins shrink sharply (from 22.8/201.5 t). No limit was changed in v0.3.'}

    # ---- propulsion ----
    points = d['points']
    pk = max(points, key=lambda p: p['throttle'])
    cr = [p for p in points if p['tag'] == 'cruise']
    cl = [p for p in points if p['tag'].startswith('climb')]
    mdot_cr = (cr[0]['mass_kg'] - cr[-1]['mass_kg']) / (cr[-1]['time_s'] - cr[0]['time_s'])
    th_cr = sum(p['required_body_x_N'] for p in cr) / len(cr)
    mdot_cl = (cl[0]['mass_kg'] - cl[-1]['mass_kg']) / (cl[-1]['time_s'] - cl[0]['time_s'])
    th_cl = sum(p['required_body_x_N'] for p in cl) / len(cl)
    prop = {
      'anchor_vs_public': [
        {'anchor': 1, 'reference': '737-800', 'model_engine_each_kN': anc[0]['engine_N']/1000.0, 'ref_engine_each_kN': 117.0,
         'residual_pct': 100*(anc[0]['engine_N']/1000.0/117.0-1), 'model_tw': 0.40, 'ref_tw_at_mtow': 2*117.0/(79016*G/1000.0)},
        {'anchor': 3, 'reference': '777-200ER', 'model_engine_each_kN': anc[2]['engine_N']/1000.0, 'ref_engine_each_kN': 418.0,
         'residual_pct': 100*(anc[2]['engine_N']/1000.0/418.0-1), 'model_tw': 0.40, 'ref_tw_at_mtow': 2*418.0/(297550*G/1000.0)},
        {'anchor': 3, 'reference': '747-400 (4 engines)', 'model_total_kN': 2*anc[2]['engine_N']/1000.0,
         'ref_total_kN': 4*276.0, 'residual_pct': 100*(2*anc[2]['engine_N']/1000.0/(4*276.0)-1), 'model_tw': 0.40,
         'ref_tw_at_mtow': 4*276.0/(396890*G/1000.0)},
      ],
      'high_altitude_lapse': {'case': 'S4_07/X093 peak', 'static_total_N': d['aircraft']['static_thrust_total_N'],
          'static_tw_at_takeoff': 0.3778176035, 'peak_full_total_N': pk['full_total_N'],
          'peak_lapse_ratio_vs_sls': pk['thrust_lapse_ratio'], 'peak_available_tw': pk['full_total_N']/(pk['mass_kg']*G),
          'peak_required_tw': pk['required_body_x_N']/(pk['mass_kg']*G),
          'note': 'the sea-level static rating must not be used at altitude: only 19.7% is available at 12.43 km / M0.737.'},
      'sfc_model': {'cruise_kg_per_s': mdot_cr, 'cruise_mean_thrust_N': th_cr,
                    'cruise_TSFC_lb_lbf_h': mdot_cr/th_cr*3600.0*9.80665,
                    'climb_kg_per_s': mdot_cl, 'climb_mean_thrust_N': th_cl,
                    'climb_TSFC_lb_lbf_h': mdot_cl/th_cl*3600.0*9.80665,
                    'note': 'derived from the S4_07/X093 point history; order-of-magnitude only; no engine deck comparison.'},
      'cycle_calibration': {'TIT_K': 1500.0, 'tutorial_TIT_K': 1600.0,
                            'T01_official': {'throttle_max': 0.8955403723341488, 'fuel_kg': 4161.444669708755},
                            'T01_tutorial': {'throttle_max': 1.0694, 'fuel_kg': 5063.59},
                            'anchor1_v02_variants': {'v0_tutorial': {'throttle_max': 1.0174}, 'v1_TIT1500': {'throttle_max': 0.8691}},
                            'note': 'TIT=1500 K copied from the official 737-800 model; bypass ratio/OPR not independently calibrated. On S4_07/X093 reverting TIT to 1600 K gave throttle 0.99438 but 30,762 kg fuel (see attribution).'},
      'public_cycle': {'CFM56-7B': {'takeoff_thrust_lbf_range': [19500, 27300], 'bypass_ratio': [5.1, 5.5], 'OPR_7B26_approx': 32.8},
                       'note': 'public CFM56-7B data reported for context; the tutorial RCAIDE engine cycle was not matched to these values.'},
      'verdict': 'Anchor-1 engine matches CFM56-7B thrust class within +2.3%; anchor-3 engine is +6.4% above a GE90-94B and its twin total is 19.4% below a 747-400 four-engine total. All anchors sit at the x15=0.40 design boundary (T/W 0.40), above public MTOW T/W 0.28-0.30, because they are not MTOW-limited type designs. The only high-altitude evidence is the model FD2 reconstruction (19.7% lapse at the S4_07/X093 peak); no public engine deck was available, so high-altitude thrust/SFC residuals are unquantified.'}

    out = {
      'schema': 'p5-a-calibration-v1',
      'scope': 'P5 A-line public-reference calibration audit of transport-tutorial-v0.3; no model file or calibration constant was changed',
      'units': 'SI (kg, m, N, K, km, s); source pounds converted where quoted; TSFC reported as lb/(lbf h) with kg/(N s) underlying value',
      'retrieval': {'date': '2026-12-18', 'tool': 'anysearch_* (search snippets + included content)', 'note': 'public values are as returned by search; unavailable full texts are marked; no independent type-certificate review'},
      'sources': SOURCES, 'public_reference': PUBLIC,
      'blocks': {'oew': oew, 'tail_volume': tail, 'structural_limits': struct, 'propulsion': prop},
      'assumptions': [
        '737-800 is the anchor type (frozen official RCAIDE model OEW 41,413 kg, area 127.562 m2); 777-200ER and 747-400 are scale references only (747 explicitly scale-only).',
        'public values carry option/source spread (notably 747-400 MZFW and OEW); both ends are reported where known.',
        'anchors are not type replicas: they only set x1 and x15 from X0. OEW/structural residual comparisons are therefore scale-level, not a type certification check.',
        'no public high-altitude turbofan deck was obtained; the FD2 throttle linear reconstruction is a model relation, not engine data.',
      ],
      'proposed_changes_not_applied': [
        'MTOW area exponent 1.25 -> ~1.10 and MZFW exponent 1.25 -> ~1.01 (fits 777-200ER and 747-400 public limits); would reduce anchor margins to 14.2/13.7/122.9 t (still positive). Requires a new model version and full anchor re-run.',
        'tail volumes: raise default x17 above 0.90 only after checking the official 737-800 geometry and tail arm definition; coverage of x17 is [0.65,1.15] so a joint tail calibration is possible in a new version.',
        'OEW: refit the 7 component laws against 737/777/747 class data before any claim of 777/747 weight fidelity; current anchors only show OEW/TOW +7% for A3 and +22% for A1 relative to public type fractions.',
        'propulsion: document the engine cycle (BPR/OPR/TIT) and obtain a public thrust-lapse/SFC deck before treating high-altitude thrust as calibrated.',
      ],
      'limitations': [
        'No re-fit, no new model version; all residuals are descriptive.',
        'Some values are from search snippets; 777-200ER MZFW and 747-400 values rely on commonly quoted Wikipedia infobox data (URLs listed) rather than primary type-certificate data.',
        'The public 737-800 wing area 127.562 m2 is the RCAIDE official-model area; a separate public brochure area was not obtained.',
        '747-400 is used only for scale ordering; no conclusion is drawn from its residual as a design target.',
      ],
    }
    (VAL / 'p5_a_calibration.json').write_text(json.dumps(out, indent=1, allow_nan=False) + '\n', encoding='utf-8')
    print('wrote p5_a_calibration.json')
    print('structural residuals', [(r['reference'], round(r['mtow_residual_pct'],1), round(r['mzfw_residual_pct'],1)) for r in srows])
    print('official V_H/V_V', round(official_vh,3), round(official_vv,3))
    print('oew rows', [(r['reference'], round(r['rel_residual_pct'],1), round(r['fraction_ratio'],3)) for r in oew_rows])


if __name__ == '__main__':
    main()