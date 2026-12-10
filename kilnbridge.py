#!/usr/bin/env python3
"""KilnBridge 0.1.2 — AD5X / KilnOS standalone G-code post-processor.
Based on djvalic/kiln-orca commit 6874f5467df4f7822720bdfdc0cc23bacf2f19cc
and the local extended mapping, travel and manual swap beta. GPL-3.0.
No Orca plugin API. Hardware validation is still required.
"""
import json
import math
import re
import urllib.error
import urllib.request
from pathlib import Path
import os
import tempfile

SLOTS = (1, 2, 3, 4)
TOOLS = (0, 1, 2, 3)
MARK = "; kiln-orca"
DEFAULTS = {"printer_url": "", "on_mismatch": "error", "if_offline": "error", "timeout": 5,
            "automatic_tool_mapping": True, "extended_tool_mapping": True,
            "strict_colour_matching": True, "prefer_lowest_remaining_spool": True, "optimize_post_purge_travel": False,
            "allow_manual_spool_swaps": False}
FAMILY = {"SILK": "PLA", "PLA+": "PLA", "PLA-S": "PLA", "PETG-HF": "PETG"}
TCMD = re.compile(r"^(\s*T)(\d+)(?=\s|$)", re.I)
START = re.compile(r"^\s*(?:PRINT_START|START_PRINT)\b", re.I)
TOOL = re.compile(r"(\bTOOL\s*=\s*)(\d+)\b", re.I)


def split_values(value):
    # Semicolons/commas inside quoted Orca strings are not delimiters.
    def split(sep):
        parts, start, quoted, escaped = [], 0, False, False
        for i, ch in enumerate(value):
            if escaped:
                escaped = False
            elif ch == '\\' and quoted:
                escaped = True
            elif ch == '"':
                quoted = not quoted
            elif ch == sep and not quoted:
                parts.append(value[start:i].strip())
                start = i + 1
        if quoted:
            return [value]
        return parts + [value[start:].strip()]
    parts = split(';')
    if len(parts) > 1:
        return parts, ';'
    return split(','), ','


def config_list(lines, key):
    pat = re.compile(r"^;\s*" + re.escape(key) + r"\s*=\s*(.*)$")
    found = None
    for line in lines:
        m = pat.match(line)
        if m:
            found = m.group(1).strip()
    if found is None:
        return []
    return [v.strip('"') for v in split_values(found)[0]]


def used_tools(lines):
    used = set()
    for key in ("filament used [mm]", "filament used [g]"):
        for i, v in enumerate(config_list(lines, key)):
            try:
                if float(v) > 0:
                    used.add(i)
            except ValueError:
                pass
    for line in lines:
        code = line.split(';', 1)[0]
        m = TCMD.match(code)
        if m:
            used.add(int(m.group(2)))
        if START.match(code):
            m = TOOL.search(code)
            if m:
                used.add(int(m.group(2)))
    return sorted(used)


def strip_previous(lines):
    out, skip = [], False
    for line in lines:
        if line.startswith(MARK + " start"):
            skip = True
            continue
        if skip and line.startswith(MARK + " end"):
            skip = False
            continue
        if not skip:
            out.append(line)
    return out


def parse_color(text):
    m = re.match(r"^#?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?$", (text or "").strip())
    if not m:
        return None
    v = int(m.group(1), 16)
    return (v >> 16 & 255, v >> 8 & 255, v & 255)


def color_distance(a, b):
    if a is None or b is None:
        return None
    rm = (a[0] + b[0]) / 2.
    dr, dg, db = a[0]-b[0], a[1]-b[1], a[2]-b[2]
    return ((2+rm/256.)*dr*dr + 4*dg*dg + (2+(255-rm)/256.)*db*db)**.5


def family(mtype):
    t = (mtype or "").strip().upper()
    t = FAMILY.get(t, t)
    return re.split(r"[-+ _]", t)[0] if t else ""


def material_rank(want, have):
    w, h = (want or "").strip().upper(), (have or "").strip().upper()
    if not h:
        return 2
    if not w or w == h:
        return 0
    if family(w) == family(h):
        return 1
    return 3


def choose(tools, filaments, slots, present):
    result = {}
    for t in tools:
        ftype, fcol = filaments.get(t, ("", None))
        best = None
        for s in SLOTS:
            if present is not None and s not in present:
                continue
            stype, scol = slots.get(s, ("", None))
            rank = material_rank(ftype, stype)
            d = color_distance(fcol, scol)
            key = (rank, d if d is not None else 1000., s != t+1, s)
            if best is None or key < best[0]:
                best = (key, s, rank, d)
        if best is not None:
            result[t] = (best[1], best[2], best[3])
    return result


def query_spool_weights(url, timeout, slots, present):
    """Read verified registered spool weights from KilnOS, not Spoolman."""
    if present is None:
        return {}
    objects = ["spoolman_slots"] + [f"AFC_lane%20lane{s}" for s in SLOTS]
    try:
        with urllib.request.urlopen(url.rstrip('/') + '/printer/objects/query?' + '&'.join(objects), timeout=timeout) as r:
            status = json.load(r)['result']['status']
        registered = status.get('spoolman_slots', {}).get('slots', {})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    result = {}
    for slot in SLOTS:
        if slot not in present:
            continue
        lane = status.get(f'AFC_lane lane{slot}', {})
        try:
            spool_id = int(lane['spool_id'])
            if spool_id <= 0 or spool_id != int(registered.get(str(slot))):
                continue
            if lane.get('load') is not True:
                continue
            weight = float(lane['weight'])
            if not math.isfinite(weight) or weight <= 0:
                continue
            material = str(lane.get('material') or '').strip().upper()
            color = parse_color(lane.get('color'))
            expected_type, expected_color = slots.get(slot, ('', None))
            if material != expected_type.strip().upper() or color is None or color != expected_color:
                continue
            vendor = str(lane.get('spool_vendor') or '').strip().casefold()
            name = str(lane.get('filament_name') or '').strip().casefold()
            if not vendor or not name:
                continue
            result[slot] = {'weight': weight, 'spool_id': spool_id,
                            'identity': (material, color, vendor, name)}
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return result


def prefer_spool(tool, matches, weights):
    """Prefer the lowest positive remaining weight among verified identical spools."""
    original = tool + 1 if tool + 1 in matches else matches[0]
    if len(matches) < 2 or not all(slot in weights for slot in matches):
        return original
    if len({weights[s]['identity'] for s in matches}) != 1:
        return original
    if len({weights[s]['spool_id'] for s in matches}) != len(matches):
        return original
    return min(matches, key=lambda s: (weights[s]['weight'], s != tool + 1, s))


def query_printer(url, timeout):
    q = url.rstrip('/') + '/printer/objects/query?ifs_materials&ifs'
    with urllib.request.urlopen(q, timeout=timeout) as r:
        st = json.load(r)['result']['status']
    mats = st.get('ifs_materials')
    if not mats:
        raise LookupError('the printer reports no IFS (ifs_materials); is it on Kiln OS?')
    slots = {int(k): ((v or {}).get('type') or '', parse_color((v or {}).get('color')))
             for k, v in (mats.get('slots') or {}).items()}
    ifs = st.get('ifs') or {}
    present = None
    if ifs.get('connected') and ifs.get('loaded_channels') is not None:
        present = set(ifs['loaded_channels'])
    return slots, present


def printer_url(cfg, ctx):
    url = (cfg.get('printer_url') or '').strip()
    if not url and ctx is not None:
        try:
            url = (ctx.config_value('print_host') or '').strip()
        except Exception:
            url = ''
    if url and not re.match(r'^https?://', url):
        url = 'http://' + url
    return url


def describe(ftype, col):
    return f"{ftype or '?'} " + ('#%02X%02X%02X' % col if col else '?')


# Explicit per-filament settings in Orca's serialized config. Do not blindly
# compact all comma-separated values: e.g. wipe_tower_x is indexed by plate.
PER_FILAMENT = set('''activate_air_filtration activate_air_filtration_during_print
activate_air_filtration_on_completion activate_chamber_temp_control
adaptive_pressure_advance adaptive_pressure_advance_bridges adaptive_pressure_advance_model
adaptive_pressure_advance_overhangs additional_cooling_fan_speed additional_fan_full_speed_layer
chamber_minimal_temperature chamber_temperature close_additional_fan_first_x_layers
close_fan_the_first_x_layers complete_print_exhaust_fan_speed cool_plate_temp
cool_plate_temp_initial_layer default_filament_colour dont_slow_down_outer_wall
during_print_exhaust_fan_speed enable_overhang_bridge_fan enable_pressure_advance
eng_plate_temp eng_plate_temp_initial_layer extruder_colour fan_cooling_layer_time
fan_max_speed fan_min_speed first_x_layer_fan_speed full_fan_speed_layer hot_plate_temp
hot_plate_temp_initial_layer idle_temperature initial_layer_fan_speed internal_bridge_fan_speed
ironing_fan_speed long_retractions_when_ec nozzle_temperature nozzle_temperature_initial_layer
nozzle_temperature_range_high nozzle_temperature_range_low overhang_fan_speed overhang_fan_threshold
pellet_flow_coefficient pressure_advance reduce_fan_stop_start_freq required_nozzle_HRC
retraction_distances_when_ec slow_down_for_layer_cooling slow_down_layer_time slow_down_min_speed
supertack_plate_temp supertack_plate_temp_initial_layer support_material_interface_fan_speed
temperature_vitrification textured_cool_plate_temp textured_cool_plate_temp_initial_layer
textured_plate_temp textured_plate_temp_initial_layer volumetric_speed_coefficients'''.split())
STATS = {'filament used [mm]', 'filament used [g]', 'filament used [cm3]', 'filament cost'}
PAIR_VECTOR = {'flush_volumes_vector', 'wiping_volumes_extruders'}
META = re.compile(r'^(;\s*([^:=]+?)\s*[:=]\s*)(.*?)(\r?\n)?$')


def compact(lines, tools, count):
    """Compact logical IDs in executable commands and known Orca metadata."""
    remap = {old: new for new, old in enumerate(tools)}
    if max(tools) >= count:
        raise ValueError('tool index exceeds filament metadata')
    out = []
    for line in lines:
        if not line.lstrip().startswith(';'):
            code, sep, comment = line.partition(';')
            m = TCMD.match(code)
            if m:
                code = code[:m.start(2)] + str(remap[int(m.group(2))]) + code[m.end(2):]
            elif START.match(code):
                code = TOOL.sub(lambda m: m.group(1)+str(remap[int(m.group(2))]), code)
            elif re.search(r'\b(?:T\d+|TOOL\s*=|EXTRUDER\s*=|CHANNEL\s*=|SLOT\s*=)', code, re.I):
                raise ValueError('unrecognized tool-bearing command: '+code.strip()[:150])
            elif re.match(r'^\s*(?:N\d+\s|IFS_|SET_MAP\b|ACTIVATE_EXTRUDER\b)', code, re.I):
                raise ValueError('unsupported mapping command: '+code.strip()[:150])
            out.append(code+sep+comment)
            continue
        m = META.match(line)
        if not m:
            out.append(line)
            continue
        prefix, key, value, end = m.groups()
        key = key.strip()
        parts, sep = split_values(value)
        if key == 'zmod_color_data':
            fields = value.split('|')
            if len(fields) != 3:
                raise ValueError('unsupported zmod_color_data layout')
            order = [int(x) for x in fields[0].split(',') if x.strip()]
            colors, types = fields[1].split(','), fields[2].split(',')
            if len(colors) != count or len(types) != count or any(x not in remap for x in order):
                raise ValueError('inconsistent zmod_color_data')
            value = '|'.join([','.join(str(remap[x]) for x in order),
                              ','.join(colors[x] for x in tools), ','.join(types[x] for x in tools)])
        elif key == 'filament':
            indices = [int(x) for x in parts]
            if any(x-1 not in remap for x in indices):
                raise ValueError('inconsistent filament header')
            value = ','.join(str(remap[x-1]+1) for x in indices)
        elif key == 'flush_volumes_matrix':
            if len(parts) != count*count:
                raise ValueError('unexpected flush_volumes_matrix size')
            value = sep.join(parts[a*count+b] for a in tools for b in tools)
        elif key in PAIR_VECTOR:
            if len(parts) == 2*count:
                value = sep.join(parts[2*a+j] for a in tools for j in (0,1))
            elif (
                key == 'wiping_volumes_extruders'
                and len(parts) == 10
                and all(v.strip() in ('70', '70.0') for v in parts)
            ):
                # Preserve OrcaSlicer's legacy default vector.
                pass
            elif len(parts) != 1:
                raise ValueError(f'unexpected {key} size: got {len(parts)}, expected {2*count} or 1')
        elif key == 'filament_self_index' and len(parts) == count:
            value = sep.join(str(i+1) for i in range(len(tools)))
        elif key in STATS or key in PER_FILAMENT or key.startswith('filament_'):
            if len(parts) == count:
                value = sep.join(parts[a] for a in tools)
            elif key in ('filament_type','filament_colour') or key in STATS:
                raise ValueError('unexpected '+key+' size')
        out.append(prefix+value+(end or '') if value != m.group(3) else line)
    if any(t not in TOOLS for t in used_tools(out)):
        raise ValueError('unsupported tool remains after compaction')
    return out, remap


# Only the known mode-2 adaptive-purge sequence is eligible. Keep this
# separate from logical tool compaction and do not edit the 3MF/profile.
_TRAVEL_MARK = '; kiln-travel: '
_NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)'
_MOVE = re.compile(r'G1(?:\s+[XYZEF]'+_NUMBER+r')+', re.I)
_PARAM = re.compile(r'([XYZEF])('+_NUMBER+r')', re.I)
_MODE = re.compile(r'SAVE_VARIABLE\s+VARIABLE=use_trash_on_print\s+VALUE=([012])', re.I)
# These commands do not move XYZ or change coordinate modes in this profile.
_PASS = re.compile(r'(?:SET_VELOCITY_LIMIT\s+ACCEL='+_NUMBER+r'|M73(?:\s+[PR]'+_NUMBER+r')+|M106(?:\s+[PS]'+_NUMBER+r')+|M104\s+S'+_NUMBER+r'|SET_FAN_SPEED\s+FAN=fanM106\s+SPEED='+_NUMBER+r'|EXCLUDE_OBJECT_(?:START|END)\s+NAME=[\w.-]+)', re.I)
_PURGE_PASS = re.compile(r'(?:_GOTO_TRASH|_SBROS_TRASH|_DISABLE_SENSOR|_ENABLE_SENSOR|M400|G4\s+P\d+|SET_FAN_SPEED\s+FAN=fanM106\s+SPEED='+_NUMBER+r')', re.I)

def _code(line):
    return line.split(';', 1)[0].strip()

def _move(code):
    if not _MOVE.fullmatch(code):
        return None
    params = _PARAM.findall(code)
    if len({k.upper() for k, _ in params}) != len(params):
        return None
    return {k.upper(): float(v) for k,v in params}

def _plain_metadata(lines, key):
    vals = [line.split('=',1)[1].strip() for line in lines if line.startswith('; '+key+' =')]
    return vals[-1] if vals else ''

# Recognize Orca's eager full-circle helical lift without altering the arc.
# Klipper uses relative I/J offsets in the XY plane. No arbitrary arcs,
# radius commands, multiple turns, or unknown coordinate modes are inferred.
_HELIX = re.compile(r'G[23](?:\s+[ZIJPF]'+_NUMBER+r')+', re.I)
_HELIX_PARAM = re.compile(r'([ZIJPF])('+_NUMBER+r')', re.I)
# Known position-preserving commands in this profile. The standard timelapse
# macro either captures in place or restores its saved position after parking.
_LIFT_PASS = re.compile(r'(?:G17|G92\s+E'+_NUMBER+r'|M400|TIMELAPSE_TAKE_FRAME|SET_PRINT_STATS_INFO\s+CURRENT_LAYER=\d+)', re.I)


def _lift_endpoint(code, executable, k, plane):
    p = k-1
    while p >= 0 and _PASS.fullmatch(code[executable[p]]):
        p -= 1
    if p < 0:
        return None
    cmd = code[executable[p]]
    mv = _move(cmd)
    if mv is not None and 'Z' in mv and 'E' not in mv:
        point = {a: mv[a] for a in 'XYZ' if a in mv}
    elif plane == 'G17' and _HELIX.fullmatch(cmd):
        params = _HELIX_PARAM.findall(cmd)
        arc = {a.upper(): float(v) for a, v in params}
        if (len(arc) != len(params) or not {'Z','I','J','F'} <= arc.keys()
                or arc.get('P',1) != 1 or not (arc['I'] or arc['J'])
                or not 0 < arc['F'] <= 30000):
            return None
        point = {'Z': arc['Z']}
    else:
        return None
    # For omitted axes, recover the most recent explicit absolute coordinates
    # from a bounded local sequence. Never cross unknown motion, another tool
    # change, or a change of coordinate mode. The arc itself stays untouched.
    for j in range(p-1, max(-1,p-65), -1):
        if len(point) == 3:
            break
        prev = code[executable[j]]
        if _PASS.fullmatch(prev) or _LIFT_PASS.fullmatch(prev):
            continue
        move = _move(prev)
        if move is None:
            return None
        for a in 'XY':
            if a in move and a not in point:
                point[a] = move[a]
    return point if len(point) == 3 else None


def optimize_post_purge_travel(lines, diagnostics=None):
    """Return (lines, count). Only optimize verified absolute mode-2 changes.

    Explicitly establish clearance at the purge-box exit, even if an IFS
    implementation restores Z early. The following XY has its own feedrate
    and its own explicit Z before the next extrusion. No extrusion edited.
    """
    def note(message):
        if diagnostics is not None:
            diagnostics.append(message)

    if any(line.startswith(_TRAVEL_MARK) for line in lines):
        note("already optimized")
        return lines, 0
    profile = _plain_metadata(lines, 'change_filament_gcode')
    if (_plain_metadata(lines, 'printer_model') != 'Flashforge AD5X'
            or _plain_metadata(lines, 'print_sequence') != 'by layer'
            or _plain_metadata(lines, 'gcode_flavor') != 'klipper'
            or _plain_metadata(lines, 'use_relative_e_distances') != '1'
            or _plain_metadata(lines, 'printable_height') != '220'
            or 'G1 X{((x_after_toolchange + 22) % 264) - 22} Y{242 - ((242 - y_after_toolchange) % 264)} F18000' not in profile
            or r'\nG1 Z{z_after_toolchange}' not in profile):
        note('unsupported printer/profile or print sequence')
        return lines, 0
    code = [_code(l) for l in lines]
    # This proof assumes the profile's normal XYZ frame. Do not optimize
    # files with explicit frame changes or homing in their executable body.
    if any(re.match(r'^(?:G(?:28|5[4-9]|9[3-9]|90\.1|91\.1)\b|SET_GCODE_OFFSET\b|SET_KINEMATIC_POSITION\b|RESTORE_GCODE_STATE\b)', c, re.I)
           or (re.match(r'^G92\b', c, re.I) and not re.fullmatch(r'G92\s+E'+_NUMBER, c, re.I))
           for c in code):
        note('unsupported coordinate-frame command')
        return lines, 0
    executable = [i for i,c in enumerate(code) if c]
    absolute = metric = relative_e = False
    mode = None
    previous_tool = None
    plane = None
    layer = None
    total = 0
    changes = {}
    for k,i in enumerate(executable):
        c = code[i]
        if c == 'G90': absolute = True
        elif c == 'G91': absolute = False
        elif c == 'G21': metric = True
        elif c == 'G20': metric = False
        elif c == 'M83': relative_e = True
        elif c == 'M82': relative_e = False
        elif c in ('G17','G18','G19'): plane = c
        lm = re.fullmatch(r'SET_PRINT_STATS_INFO\s+CURRENT_LAYER=(\d+)', c)
        if lm: layer = int(lm.group(1))
        m = _MODE.fullmatch(c)
        if m: mode = int(m.group(1))
        if not re.fullmatch(r'T[0-3]',c):
            continue
        old = previous_tool
        previous_tool = c
        if old is None or old == c:
            continue
        total += 1
        def skip(reason):
            note(f'line {i+1}, layer {layer if layer is not None else "?"}, {old}->{c}: {reason}')
        if not (absolute and metric and relative_e and mode == 2):
            skip('not absolute metric relative-E mode 2'); continue
        before = _lift_endpoint(code, executable, k, plane)
        if before is None:
            skip('unsupported or unknown pre-swap lift endpoint'); continue
        if k+1 >= len(executable) or code[executable[k+1]] != '_GOTO_TRASH':
            skip('missing immediate purge-box move'); continue
        # The entire purge must contain only known macros and E-only moves.
        # Track the final wipe, FLUSH_END and sensor restore explicitly.
        q = k+1
        wipe = False
        while q < len(executable) and q-k <= 100:
            j = executable[q]; cmd = code[j]
            if cmd == '_SBROS_TRASH': wipe = True
            if cmd == '_GOTO_TRASH': wipe = False
            if cmd == '_ENABLE_SENSOR': break
            mv = _move(cmd)
            if not (_PURGE_PASS.fullmatch(cmd) or (mv and 'E' in mv and set(mv) <= {'E','F'})):
                break
            q += 1
        if q >= len(executable) or code[executable[q]] != '_ENABLE_SENSOR' or not wipe:
            skip('unrecognized purge or missing final wipe'); continue
        if not any(l.strip() == '; FLUSH_END' for l in lines[i:executable[q]]):
            skip('missing FLUSH_END'); continue
        q += 1
        if q >= len(executable) or not re.fullmatch(r'SET_FAN_SPEED FAN=fanM106 SPEED='+_NUMBER, code[executable[q]]):
            skip('missing post-purge fan command'); continue
        q += 1
        if q+1 >= len(executable):
            skip('missing return pair'); continue
        rxy,rz = executable[q:q+2]
        xy,z = _move(code[rxy]),_move(code[rz])
        if not xy or set(xy) != {'X','Y','F'} or xy['F'] != 18000 or not z or set(z) != {'Z'}:
            skip('unrecognized return pair'); continue
        if max(abs(xy[a]-before[a]) for a in ('X','Y')) > .002:
            skip('return XY does not match lift endpoint'); continue
        # Subsequent commands: allow only known non-motion commands until
        # a full absolute XY move with explicit F, then an explicit Z.
        q += 2
        while q < len(executable) and _PASS.fullmatch(code[executable[q]]): q += 1
        if q >= len(executable):
            skip('missing destination'); continue
        dest = _move(code[executable[q]])
        if not dest or set(dest) != {'X','Y','F'} or not 0 < dest['F'] <= 30000:
            skip('destination lacks full XY and feedrate'); continue
        q += 1
        while q < len(executable) and _PASS.fullmatch(code[executable[q]]): q += 1
        if q >= len(executable):
            skip('missing destination Z'); continue
        dz = _move(code[executable[q]])
        if not dz or not {'Z'} <= dz.keys() or not set(dz) <= {'Z','F'} or dz['Z'] != z['Z']:
            skip('destination Z does not match original lowering'); continue
        # Limit to normal bed coordinates, with headroom for a 5 mm lift.
        if not all(0 <= point[a] <= 220 for point in (before, dest) for a in ('X','Y')):
            skip('XY outside supported bed bounds'); continue
        if not 0 <= z['Z'] <= before['Z'] <= 210:
            skip('insufficient verified Z clearance'); continue
        # In a by-layer print, the existing Z-hop height is at or above
        # the printed layer. Lift 5 mm more at the box exit, not over the part.
        clearance = round(before['Z']+5, 5)
        newline = '\r\n' if lines[rxy].endswith('\r\n') else '\n'
        changes[rxy] = f'{_TRAVEL_MARK}skipped return to previous XY; lift at box exit{newline}G1 Z{clearance:g} F800{newline}'
        changes[rz] = f'{_TRAVEL_MARK}defer lowering Z until next explicit XY destination{newline}'
    note(f'tool changes detected: {total}; optimized {len(changes)//2}; skipped {total-len(changes)//2}')
    if not changes: return lines, 0
    out = [part for i,line in enumerate(lines)
           if not re.match(r'^;\s*MD5\s*:',line,re.I)
           for part in changes.get(i,line).splitlines(keepends=True)]
    return out, len(changes)//2


def atomic_write(path, lines):
    p = Path(path)
    fd, temp = tempfile.mkstemp(prefix=p.name+'.', dir=p.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.writelines(lines)
        os.chmod(temp, p.stat().st_mode & 0o777)
        os.replace(temp, p)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def process(path, cfg, ctx=None, query=None):
    query = query or query_printer
    cfg = {**DEFAULTS, **cfg}
    with open(path, 'r', encoding='utf-8', newline='') as f:
        lines = strip_previous(f.readlines())
    tools = used_tools(lines)
    if not tools:
        return True, 'no tools used, file unchanged'
    extended = any(t not in TOOLS for t in tools)
    if extended and not cfg.get('extended_tool_mapping', True):
        return False, 'extended logical tool mapping disabled'
    if len(tools) > len(SLOTS):
        return False, 'plate uses more than four logical filaments; file unchanged'
    types = config_list(lines, 'filament_type')
    colors = config_list(lines, 'filament_colour')
    filaments = {t: (types[t] if t < len(types) else '',
                     parse_color(colors[t]) if t < len(colors) else None) for t in tools}
    url = printer_url(cfg, ctx)
    if not url:
        return (not extended and cfg['if_offline'] != 'error', 'no printer_url set, file unchanged')
    try:
        slots, present = query(url, float(cfg.get('timeout') or 3))
    except (OSError, urllib.error.URLError, ValueError, KeyError, LookupError) as e:
        return (not extended and cfg['if_offline'] != 'error', f'printer {url} not reachable or not Kiln OS ({e}), file unchanged')
    if cfg.get('strict_colour_matching'):
        if present is None or any(not a or b is None for a,b in filaments.values()):
            return False, 'cannot verify loaded slots or filament metadata'
        weights = {}
        if cfg.get('prefer_lowest_remaining_spool', True) and query is query_printer:
            weights = query_spool_weights(url, float(cfg.get('timeout') or 3), slots, present)
        picks = {}
        for t, (kind, color) in filaments.items():
            matches = [slot for slot in sorted(present) if slot in SLOTS
                       and slots.get(slot, ('',None))[0].strip().upper() == kind.strip().upper()
                       and slots.get(slot, ('',None))[1] == color]
            if not matches:
                return False, f'T{t} {describe(kind,color)} has no exact loaded match'
            slot = prefer_spool(t, matches, weights)
            if weights:
                occupied = {v[0] for v in picks.values()}
                available = [m for m in matches if m not in occupied]
                if slot in occupied and available:
                    slot = prefer_spool(t, available, weights)
            picks[t] = (slot, 0, 0.)
        if len({v[0] for v in picks.values()}) != len(tools):
            return False, 'multiple tools select the same slot; use distinct registered spools'
    else:
        picks = choose(tools, filaments, slots, present)
    if extended:
        if len(types) != len(colors) or max(tools) >= len(colors) or any(not a or b is None for a,b in filaments.values()):
            return False, 'incomplete filament metadata, file unchanged'
        if present is None or any(t not in picks or picks[t][1] == 3 or picks[t][2] is None for t in tools):
            return False, 'cannot safely map all extended tools to loaded slots, file unchanged'
        if len({picks[t][0] for t in tools}) != len(tools):
            return False, 'multiple extended tools select the same slot; verify loaded materials and colours, file unchanged'
        # Extended remaps require exact colours. Ordinary upstream behavior
        # (including nearest-colour mapping) is retained for T0-T3 files.
        if any(picks[t][2] != 0 for t in tools):
            return False, 'extended tools require exact slot colours; verify IFS materials, file unchanged'
        try:
            lines, renumber = compact(lines, tools, len(colors))
        except (ValueError, KeyError) as e:
            return False, f'cannot safely compact tools: {e}; file unchanged'
    else:
        renumber = {t:t for t in tools}
    out, problems = [], []
    for t in tools:
        want = describe(*filaments[t])
        if t not in picks:
            problems.append(f'T{t} ({want}): no slot has filament')
            continue
        s, rank, d = picks[t]
        have = describe(*slots.get(s, ('', None)))
        if rank == 3:
            problems.append(f'T{t} ({want}): no slot has this material (closest slot {s}: {have})')
            if cfg['on_mismatch'] != 'error':
                out.append(f'{MARK}: T{t} {want}: no matching slot, left on slot {t+1}\n')
            continue
        note = '' if rank == 0 else (' (same family)' if rank == 1 else ' (slot type not set)')
        if d is not None and d > 150:
            note += ' (colour differs)'
        label = f'T{t}' if not extended else f'original T{t} -> T{renumber[t]}'
        out.append(f'{MARK}: {label} {want} -> slot {s} {have}{note}\n')
        out.append(f'IFS_MAP_TOOL TOOL={renumber[t]} SLOT={s}\n')
    if problems and cfg['on_mismatch'] == 'error':
        return False, "IFS slots don't match the file: " + '; '.join(problems)
    optimized = 0
    diagnostics = []
    if cfg.get('optimize_post_purge_travel') is True:
        # Shared or incomplete mappings cannot guarantee a real lane swap.
        if not problems and len(picks) == len(tools) and len({picks[t][0] for t in tools}) == len(tools):
            lines, optimized = optimize_post_purge_travel(lines, diagnostics)
        else:
            diagnostics.append('travel skipped: incomplete or shared lane mapping')
    block = [f'{MARK} start (tool map from {url})\n'] + out + [f'{MARK} end\n']
    at = 1 if lines and lines[0].startswith(';') else 0
    lines[at:at] = block
    atomic_write(path, lines)
    maps = ', '.join(f'T{t}->T{renumber[t]}->slot {picks[t][0]}' if extended else f'T{t}->slot {picks[t][0]}' for t in tools if t in picks and picks[t][1] != 3) or 'no tool mapped'
    return True, maps + (('; ' + '; '.join(problems)) if problems else '') + (f"; optimized {optimized} post-purge returns" + ''.join('\n'+d for d in diagnostics) if cfg.get("optimize_post_purge_travel") is True else "")


LAYER = re.compile(r"^\s*SET_PRINT_STATS_INFO\b.*\bCURRENT_LAYER=(\d+)\b", re.I)


def tool_sequence(lines):
    """Return (tool, line number, last reported layer) in execution order."""
    events = []
    layer = None
    start_seen = False
    for i, line in enumerate(lines, 1):
        code = line.split(';', 1)[0]
        m = LAYER.search(code)
        if m:
            layer = int(m.group(1))
        if START.match(code):
            m = TOOL.search(code)
            if start_seen or not m:
                raise ValueError('expected one print-start command with explicit TOOL=')
            start_seen = True
            events.append((int(m.group(2)), i, layer))
        elif TCMD.match(code):
            if not start_seen:
                raise ValueError('tool selection before PRINT_START')
            events.append((int(TCMD.match(code).group(2)), i, layer))
    if not events or not start_seen:
        raise ValueError('no explicit PRINT_START tool found')
    if set(t for t, _, _ in events) != set(used_tools(lines)):
        raise ValueError('filament statistics and executable tool sequence disagree')
    return events


def manual_swap_plan(lines, initial=None):
    """Read-only plan; choose farthest-next-use inactive lane on each miss.

    initial: {physical slot: original logical tool or None}; default loads
    first four distinct tools in order. Never evicts the active lane.
    """
    from collections import defaultdict, deque
    events = tool_sequence(lines)
    order = list(dict.fromkeys(t for t, _, _ in events))
    types, colors = config_list(lines, 'filament_type'), config_list(lines, 'filament_colour')
    if any(t >= len(types) or t >= len(colors) or not types[t] or parse_color(colors[t]) is None for t in order):
        raise ValueError('incomplete material/colour metadata')
    if initial is None:
        initial = dict(zip(SLOTS, order[:4]))
    if any(s not in SLOTS for s in initial):
        raise ValueError('initial slot outside 1-4')
    resident = {s: initial.get(s) for s in SLOTS}
    loaded = [t for t in resident.values() if t is not None]
    if len(loaded) != len(set(loaded)) or any(t not in order for t in loaded):
        raise ValueError('initial slots must contain distinct tools used by this plate')
    if events[0][0] not in loaded:
        raise ValueError('initial print tool must already be loaded')
    future = defaultdict(deque)
    for i, (t, _, _) in enumerate(events):
        future[t].append(i)
    active = None
    swaps, selections = [], []
    for i, (t, line, layer) in enumerate(events):
        future[t].popleft()
        slot = next((s for s in SLOTS if resident[s] == t), None)
        if slot is None:
            candidates = [s for s in SLOTS if s != active]
            def priority(s):
                old = resident[s]
                # Empty first; otherwise evict a tool used furthest in future.
                return (old is None, future[old][0] if future[old] else float('inf'), -s)
            slot = max(candidates, key=priority)
            swaps.append({'line': line, 'layer': layer, 'slot': slot,
                          'remove': resident[slot], 'insert': t, 'active_slot': active})
            resident[slot] = t
        selections.append({'line': line, 'logical_tool': t, 'slot': slot})
        active = slot
    return {'initial': {s: initial.get(s) for s in SLOTS}, 'swaps': swaps,
            'selections': selections, 'filaments': {t: (types[t], colors[t]) for t in order}}


def format_swap_plan(plan, limit=None):
    def label(t):
        if t is None:
            return 'empty/unused'
        kind, color = plan['filaments'][t]
        return f'T{t} {kind} {color}'
    out = ['MANUAL SWAP PREVIEW — not executable G-code', 'Initial loading:']
    out.extend(f'  Slot {s}: {label(t)}' for s, t in plan['initial'].items())
    swaps = plan['swaps']
    out.append(f'Manual exchanges required: {len(swaps)}')
    for j, event in enumerate(swaps if limit is None else swaps[:limit], 1):
        layer = event['layer'] if event['layer'] is not None else 'unknown'
        out.append(f"  {j}. Before line {event['line']} (last reported layer {layer}): "
                   f"slot {event['slot']}: {label(event['remove'])} -> {label(event['insert'])}; "
                   f"active slot {event['active_slot']} stays loaded")
    if limit is not None and len(swaps) > limit:
        out.append(f'  ... {len(swaps)-limit} additional exchanges')
    return '\n'.join(out)


def initial_from_printer(lines, slots, present):
    """Require unambiguous exact matches; other loaded spools are replaceable."""
    if present is None:
        raise ValueError('IFS loaded slots could not be verified')
    tools = used_tools(lines)
    types, colors = config_list(lines, 'filament_type'), config_list(lines, 'filament_colour')
    result = {}
    for slot in SLOTS:
        if slot not in present:
            continue
        kind, color = slots.get(slot, ('', None))
        matches = [t for t in tools if t < len(types) and t < len(colors)
                   and kind.strip().upper() == types[t].strip().upper()
                   and color is not None and color == parse_color(colors[t])]
        if len(matches) > 1:
            raise ValueError(f'ambiguous logical tools for slot {slot}; use standalone preview with --initial')
        if matches and matches[0] not in result.values():
            result[slot] = matches[0]
    return result

BETA_MARK = "; manual-swap-beta v2"
ALLOWED = set("""G0 G1 G2 G3 G4 G21 G90 G91 G92 M73 M82 M83 M104 M106 M107
M109 M140 M190 M400 SET_VELOCITY_LIMIT SET_PRINT_STATS_INFO
SET_FAN_SPEED TIMELAPSE_TAKE_FRAME EXCLUDE_OBJECT_DEFINE EXCLUDE_OBJECT_START
EXCLUDE_OBJECT_END LED_ON LED_OFF PRINT_START PRINT_END RESPOND SAVE_VARIABLE
_GOTO_TRASH _SBROS_TRASH _DISABLE_SENSOR _ENABLE_SENSOR""".split())

def compile_manual_swap(lines, initial=None):
    """Explicitly limited beta for the tested adaptive-purge command set."""
    if any(l.startswith(BETA_MARK) for l in lines):
        raise ValueError("already compiled; use the original export")
    if any(l.startswith(MARK + " start") for l in lines):
        raise ValueError("export a fresh file with the mapping plugin disabled")
    plan = manual_swap_plan(lines, initial)
    if len(plan['filaments']) <= 4 or not plan['swaps']:
        raise ValueError("use the normal mapping plugin for this plate")
    if any(kind.upper() != "PLA" for kind, color in plan['filaments'].values()):
        raise ValueError("this beta supports PLA-only jobs")
    if any(t is None for t in plan['initial'].values()):
        raise ValueError("this beta requires four identified initial spools")
    if len({(kind.upper(), parse_color(color)) for kind, color in plan['filaments'].values()}) != len(plan['filaments']):
        raise ValueError("identical material/colour identities are ambiguous")
    for l in lines:
        code = l.split(';', 1)[0].strip()
        if not code:
            continue
        if re.fullmatch(r'T\d+', code, re.I):
            continue
        cmd = code.split()[0].upper()
        if cmd not in ALLOWED or re.search(r'\b(?:T\d+|TOOL\s*=|CHANNEL\s*=|SLOT\s*=|EXTRUDER\s*=)', code, re.I) and cmd != "PRINT_START":
            raise ValueError("unreviewed command: "+code[:120])
        if cmd == 'SAVE_VARIABLE' and not re.fullmatch(r'SAVE_VARIABLE VARIABLE=use_trash_on_print VALUE=[12]', code, re.I):
            raise ValueError("unreviewed SAVE_VARIABLE: "+code)
    # This beta deliberately requires the exact startup and purge mode contract.
    modes=[(i,l.split(';',1)[0].strip()) for i,l in enumerate(lines,1)
           if re.match(r'^\s*SAVE_VARIABLE\b',l,re.I)]
    events=tool_sequence(lines)
    if len(modes)!=2 or modes[0][1].upper()!='SAVE_VARIABLE VARIABLE=USE_TRASH_ON_PRINT VALUE=1' or modes[1][1].upper()!='SAVE_VARIABLE VARIABLE=USE_TRASH_ON_PRINT VALUE=2' or not modes[0][0]<events[0][1]<modes[1][0]<events[1][1]:
        raise ValueError("expected full startup purge followed by slicer purge mode 2")
    # Each original tool transition must have a different physical lane from
    # the preceding tool. A same-lane transition would be optimized away.
    for prev,cur in zip(plan['selections'],plan['selections'][1:]):
        if prev['logical_tool']!=cur['logical_tool'] and prev['slot']==cur['slot']:
            raise ValueError("logical transition would reuse the active lane")
    by_line={x['line']:x for x in plan['selections']}
    swaps={x['line']:x for x in plan['swaps']}
    def color(t):
        return "%02X%02X%02X" % parse_color(plan['filaments'][t][1])
    def check(slot,t,active=None,ack=0):
        return f"MANUAL_SWAP_CHECK SLOT={slot} COLOR={color(t)} ACTIVE={active or 0} ACK={ack}\n"
    result=[BETA_MARK+"\n",
            "; Original logical filament metadata retained; physical lanes are reused.\n",
            "; Requires manual_swap_beta.cfg, identity mapping and human confirmation.\n"]
    active=None
    for i,l in enumerate(lines,1):
        if l.startswith("; MD5:"):
            continue # do not preserve a stale checksum
        if i not in by_line:
            result.append(l)
            continue
        ev=by_line[i]; t,slot=ev['logical_tool'],ev['slot']
        if active is None:
            for s,old in plan['initial'].items():
                result.append(check(s,old))
            result.append(TOOL.sub(lambda m:m.group(1)+str(slot-1),l))
        else:
            if i in swaps:
                sw=swaps[i]
                if sw['active_slot']!=active or slot==active:
                    raise ValueError("unsafe exchange")
                result.append(check(slot,sw['remove'],active))
                result.append(f"MANUAL_SWAP_PAUSE SLOT={slot} OLD={color(sw['remove'])} NEW={color(t)} ACTIVE={active}\n")
                result.append(check(slot,t,active,1))
            else:
                result.append(check(slot,t,active))
            result.append(TCMD.sub(lambda m:m.group(1)+str(slot-1),l,count=1))
        result.append(check(slot,t,slot))
        active=slot
    return result,plan



# Standalone interface. Work on a private copy; publish only after success.
BRIDGE_MARK = '; kilnbridge v0.1.2'
BRIDGE_PREFIX = '; kilnbridge v'
CONFIG_PATH = Path.home() / '.config/kilnbridge/config.json'


def load_settings(path):
    settings = dict(DEFAULTS)
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            raise ValueError('config must be a JSON object')
        unknown = set(data) - set(DEFAULTS)
        if unknown:
            raise ValueError('unknown config keys: ' + ', '.join(sorted(unknown)))
        settings.update(data)
    for key, val in DEFAULTS.items():
        if isinstance(val, bool) and not isinstance(settings[key], bool):
            raise ValueError(f'{key} must be true or false')
    if settings['if_offline'] not in ('skip','error') or settings['on_mismatch'] not in ('keep','error'):
        raise ValueError('invalid mismatch/offline setting')
    if not 0 < float(settings['timeout']) <= 60:
        raise ValueError('timeout must be >0 and <=60')
    return settings


def printer_snapshot(url, timeout):
    if not url:
        raise ValueError('set printer_url in the KilnBridge configuration')
    with urllib.request.urlopen(url.rstrip('/')+'/printer/objects/query?ifs&ifs_materials', timeout=timeout) as r:
        st = json.load(r)['result']['status']
    ifs = st['ifs']; mats = st['ifs_materials']
    if not ifs.get('connected') or ifs.get('channel_count') != 4 or ifs.get('error'):
        raise ValueError('IFS not connected, not four-slot, or reporting an error')
    if ifs.get('map_mode') != 'fixed':
        raise ValueError('IFS mapping mode must be fixed (set while idle)')
    slots = {int(k): ((v or {}).get('type') or '', parse_color((v or {}).get('color')))
             for k,v in mats['slots'].items()}
    return slots, set(ifs['loaded_channels']), ifs


def require_macros(url, timeout):
    with urllib.request.urlopen(url.rstrip('/')+'/printer/objects/list', timeout=timeout) as r:
        objects = set(json.load(r)['result']['objects'])
    needed = {'gcode_macro MANUAL_SWAP_CHECK','gcode_macro MANUAL_SWAP_PAUSE','gcode_macro MANUAL_SWAP_CONFIRM'}
    if not needed <= objects:
        raise ValueError('manual swap beta macros are missing on the printer')


def transform(lines, cfg, snapshot=printer_snapshot, macro_check=require_macros):
    cfg = dict(DEFAULTS, **cfg)
    if any(l.startswith(BRIDGE_PREFIX) for l in lines):
        raise ValueError('already processed by KilnBridge; export fresh G-code')
    if any(l.startswith(BETA_MARK) or l.startswith(_TRAVEL_MARK) or l.startswith(MARK+': original T') for l in lines):
        raise ValueError('already transformed by earlier tools; use a fresh export')
    original = lines
    lines = strip_previous(lines)
    tools = used_tools(lines)
    if not tools:
        raise ValueError('no tools detected')
    url = printer_url(cfg, None)
    if not cfg['automatic_tool_mapping']:
        if any(t not in TOOLS for t in tools):
            raise ValueError('unsupported tools with automatic mapping disabled')
        if cfg['optimize_post_purge_travel']:
            raise ValueError('travel optimization requires verified mapping')
        return original, 'all transformations disabled'
    if not url:
        raise ValueError('cannot verify printer: set printer_url in the KilnBridge configuration')
    try:
        slots,present,ifs = snapshot(url,float(cfg['timeout']))
    except (OSError, ValueError, KeyError, LookupError) as e:
        if isinstance(e, OSError) and cfg['if_offline']=='skip' and all(t in TOOLS for t in tools):
            return original, f'printer unavailable; unchanged: {e}'
        raise ValueError(f'cannot verify printer: {e}') from e
    if len(tools)>4:
        if not cfg['allow_manual_spool_swaps']:
            raise ValueError('more than four colours on this plate; use --plan or enable experimental swaps')
        if not cfg['extended_tool_mapping']:
            raise ValueError('extended mapping disabled')
        if ifs.get('busy') or ifs.get('tube_blocked'):
            raise ValueError('IFS is busy or blocked')
        if ifs.get('auto_refill') and ifs.get('refill_match')!='exact':
            raise ValueError('manual beta requires exact auto-refill matching, or auto-refill off')
        if ifs.get('tool_map') != {str(i):i+1 for i in range(4)}:
            raise ValueError('manual beta requires identity mapping (T0-T3 to slots 1-4)')
        macro_check(url,float(cfg['timeout']))
        initial=initial_from_printer(lines,slots,present)
        out,plan=compile_manual_swap(lines,initial)
        msg=format_swap_plan(plan).replace('MANUAL SWAP PREVIEW — not executable G-code','EXPERIMENTAL MANUAL SWAP PLAN')
        if cfg['optimize_post_purge_travel']:
            msg+='\nTravel optimization skipped for manual-swap beta.'
    else:
        with tempfile.TemporaryDirectory(prefix='kilnbridge-') as d:
            p=Path(d)/'job.gcode'
            p.write_text(''.join(lines),encoding='utf-8',newline='')
            ok,msg=process(p,cfg,query=lambda u,t:(slots,present))
            if not ok:
                raise ValueError(msg)
            with p.open(encoding='utf-8',newline='') as f:
                out=f.readlines()
    out=[l for l in out if not re.match(r'^;\s*MD5\s*:',l,re.I)]
    out.insert(0,BRIDGE_MARK+'\n')
    return out,msg


def main(argv=None):
    import argparse,sys
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('gcode',type=Path,help='Orca supplies the G-code path as the final argument')
    parser.add_argument('--config',type=Path,default=CONFIG_PATH)
    parser.add_argument('--plan',action='store_true',help='offline manual exchange preview; no changes')
    parser.add_argument('--initial',help='four comma-separated tool numbers, only with --plan')
    parser.add_argument('--dry-run',action='store_true',help='query and transform, but do not write')
    parser.add_argument('--output',type=Path,help='write a new file instead of modifying the input')
    args=parser.parse_args(argv)
    try:
        with args.gcode.open(encoding='utf-8',newline='') as f:
            lines=f.readlines()
        if args.plan:
            if args.output or args.dry_run:
                raise ValueError('--plan cannot be combined with --output or --dry-run')
            initial=None
            if args.initial:
                v=[int(t) for t in args.initial.split(',')]
                if len(v)!=4:
                    raise ValueError('--initial needs four tool numbers')
                initial=dict(zip(SLOTS,v))
            print(format_swap_plan(manual_swap_plan(lines,initial)))
            return 0
        if args.initial:
            raise ValueError('--initial is for offline --plan only; executable jobs use verified IFS slots')
        if args.dry_run and args.output:
            raise ValueError('choose --dry-run or --output')
        cfg=load_settings(args.config)
        out,msg=transform(lines,cfg)
        if not args.dry_run:
            if args.output:
                if args.output.resolve()==args.gcode.resolve():
                    raise ValueError('--output must differ from input')
                # Exclusive create, never overwrite an existing destination.
                with args.output.open('x',encoding='utf-8',newline='') as f:
                    f.writelines(out)
            elif out!=lines:
                atomic_write(args.gcode,out)
        print('KilnBridge: '+msg)
        return 0
    except (OSError,ValueError,KeyError,TypeError,LookupError) as e:
        print('KilnBridge: '+str(e),file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
