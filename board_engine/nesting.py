"""
2D nesting of cut parts onto sheets (paper or board).

Algorithm: MaxRects on each part's cut-profile bounding box at the allowed orientations, opening new
sheets as needed. A few part orders (largest area first, longest side, width, height, perimeter) and two
placement rules (best short side fit, best area fit) are packed and the layout with the fewest sheets is
kept (ties keep the first: largest area, best short side fit). For jobs with shaped (non-rectangular)
parts a true-shape pass also runs: the real outlines, grown by half the spacing, are rasterised onto a
grid and placed bottom-left first at 0 / 90 / 180 / 270 deg; it is used only when it needs fewer sheets
and its real polygons pass the overlap / spacing check. A final pass checks real polygon
overlap/spacing and the usable-area boundary.

Sheet coordinates: millimetres, origin top-left, +y down (paper / SVG convention). A part
is shown as seen from its local +z face, never mirrored:
    sheet = (R(rot)·p).x + tx,  -(R(rot)·p).y + ty
"""
import math

from . import geometry as G
from .deadline import check as check_budget
from .model import Plate, feature_polygon, material_of

SHEET_PRESETS = {
    'A4': (297.0, 210.0), 'A3': (420.0, 297.0), 'A2': (594.0, 420.0),
    'Letter': (279.4, 215.9), 'Tabloid': (431.8, 279.4),
    'board-600x400': (600.0, 400.0), 'board-800x600': (800.0, 600.0),
    'board-1220x610': (1220.0, 610.0), 'board-2440x1220': (2440.0, 1220.0),
}
ROTATION_MODES = ('none', 'orthogonal')


class NestingError(ValueError):
    pass


def resolve_sheet(opts, design):
    preset = opts.get('preset')
    if preset:
        if preset not in SHEET_PRESETS:
            raise NestingError(f"unknown sheet preset '{preset}'; choose one of {sorted(SHEET_PRESETS)}")
        w, h = SHEET_PRESETS[preset]
    else:
        w = float(opts.get('width', design['sheet']['width']))
        h = float(opts.get('height', design['sheet']['height']))
    if opts.get('orientation') == 'portrait':
        w, h = min(w, h), max(w, h)
    elif opts.get('orientation', 'landscape') == 'landscape':
        w, h = max(w, h), min(w, h)
    margin = float(opts.get('margin', 10.0))
    spacing = float(opts.get('spacing', design['sheet'].get('spacing', 6.0)))
    proc = design.get('process')
    if proc and proc.get('tool_diameter') and not design['sheet'].get('shared_edges'):
        from .manufacturing import process_limits      # a router bit needs its own width between parts, plus a margin
        spacing = max(spacing, process_limits(design)['part_spacing_min'])
    title = float(opts.get('title_block', 0.0))  # reserved strip at the bottom (printed title block)
    for name, v, lo, hi in (('width', w, 20, 5000), ('height', h, 20, 5000), ('margin', margin, 0, 200),
                            ('spacing', spacing, 0, 100), ('title_block', title, 0, 100)):
        if not (lo <= v <= hi):
            raise NestingError(f'{name} must be between {lo} and {hi} mm')
    usable = (margin, margin, w - margin, h - margin - title)
    if usable[2] - usable[0] < 10 or usable[3] - usable[1] < 10:
        raise NestingError('margins leave no usable area on the sheet')
    rot = opts.get('rotation', 'orthogonal')
    if rot not in ROTATION_MODES:
        raise NestingError(f'rotation must be one of {ROTATION_MODES}')
    return {'name': preset or 'custom', 'width': w, 'height': h, 'margin': margin, 'spacing': spacing,
            'title_block': title, 'usable': usable, 'rotation': rot}


def transform_point(p, rot, tx, ty):
    a = math.radians(rot)
    c, s = math.cos(a), math.sin(a)
    x, y = p[0] * c - p[1] * s, p[0] * s + p[1] * c
    return [x + tx, -y + ty]


def _rotated_bbox(poly, rot):
    pts = [transform_point(p, rot, 0, 0) for p in poly]
    return G.bbox(pts)


class _MaxRects:
    def __init__(self, x0, y0, x1, y1, rule='bssf'):
        self.free = [(x0, y0, x1 - x0, y1 - y0)]
        self.rule = rule

    def find(self, w, h):
        best = None
        for fx, fy, fw, fh in self.free:
            if w <= fw + 1e-9 and h <= fh + 1e-9:
                fit = (min(fw - w, fh - h), max(fw - w, fh - h))
                score = (fit + (fy, fx)) if self.rule == 'bssf' else (fw * fh - w * h,) + fit + (fy, fx)
                if best is None or score < best[0]:
                    best = (score, (fx, fy))
        return best

    def place(self, x, y, w, h):
        new, split = [], []                 # split: indexes in `new` of rectangles created by this placement
        for fx, fy, fw, fh in self.free:
            if x >= fx + fw or x + w <= fx or y >= fy + fh or y + h <= fy:
                new.append((fx, fy, fw, fh))
                continue
            if x > fx:
                split.append(len(new))
                new.append((fx, fy, x - fx, fh))
            if x + w < fx + fw:
                split.append(len(new))
                new.append((x + w, fy, fx + fw - x - w, fh))
            if y > fy:
                split.append(len(new))
                new.append((fx, fy, fw, y - fy))
            if y + h < fy + fh:
                split.append(len(new))
                new.append((fx, y + h, fw, fy + fh - y - h))
        def inside(i, j):
            r, o = new[i], new[j]
            return (j != i and r[0] >= o[0] - 1e-9 and r[1] >= o[1] - 1e-9 and r[0] + r[2] <= o[0] + o[2] + 1e-9
                    and r[1] + r[3] <= o[1] + o[3] + 1e-9 and (r != o or j < i))
        # prune contained rectangles. The untouched ones were pruned against each other last time (none contains
        # another), so only pairs involving a new split rectangle can be contained: thousands of free rectangles stay
        # fast, with exactly the same result as comparing every pair.
        is_split = set(split)
        self.free = [r for i, r in enumerate(new)
                     if not any(inside(i, j) for j in (range(len(new)) if i in is_split else split))]


def part_area(plate):
    a = abs(G.signed_area(plate.cut))
    for _f, poly in plate.feature_polys:
        a -= abs(G.signed_area(poly))
    return a


def stock_key(design, comp):
    """Parts may share a sheet only when they are cut from the same stock board."""
    m = material_of(design, comp)
    if design.get('color_sheets') and comp.get('colors'):    # pre-coloured stock: each colour has its own sheets
        return (m['name'], m['type'], m['thickness'], comp['colors']['front'])
    return (m['name'], m['type'], m['thickness'])


def _allowed_rotations(pl, sheet):
    """Rotations (deg) a part may take on the sheet. Declared grain must run along the sheet's long side
    (the grain of plywood / veneered and solid stock); grain_locked forbids rotation altogether."""
    grain = pl.comp.get('grain')
    if grain in ('x', 'y'):
        sheet_axis = 'x' if sheet['width'] >= sheet['height'] else 'y'
        return [0.0 if grain == sheet_axis else 90.0], True
    if sheet['rotation'] == 'orthogonal' and not pl.comp.get('grain_locked'):
        return [0.0, 90.0], False
    return [0.0], False


def nest(design, opts=None):
    opts = opts or {}
    sheet = resolve_sheet(opts, design)
    ux0, uy0, ux1, uy1 = sheet['usable']
    sp = sheet['spacing']
    plates = [Plate(design, c) for c in design['components']]

    groups, unplaced = {}, []
    for pl in plates:
        allowed, grain = _allowed_rotations(pl, sheet)
        options = []
        for r in allowed:
            x0, y0, x1, y1 = _rotated_bbox(pl.cut, r)
            w, h = x1 - x0, y1 - y0
            if w <= ux1 - ux0 + 1e-9 and h <= uy1 - uy0 + 1e-9:
                options.append((r, w, h, x0, y0))
        if not options:
            x0, y0, x1, y1 = pl.bbox2d
            unplaced.append({'id': pl.id, 'code': 'PART_EXCEEDS_SHEET',
                             'message': f"'{pl.id}' ({x1 - x0:.1f} x {y1 - y0:.1f} mm) does not fit the usable "
                                        f"{ux1 - ux0:.0f} x {uy1 - uy0:.0f} mm area"
                                        + (" with its grain along the sheet" if grain else
                                           " (rotation not permitted)" if len(allowed) == 1 else "") + "."})
            continue
        groups.setdefault(stock_key(design, pl.comp), []).append((pl, options, grain))

    sheets, placements = [], []
    # Thickest stock first, then by name: deterministic sheet numbering
    for key in sorted(groups, key=lambda k: (-k[2], k[0], k[1], k[3:])):
        stock = {'material': key[0], 'type': key[1], 'thickness': key[2], **({'color': key[3]} if len(key) > 3 else {})}
        first = len(sheets)
        best = None
        # no packing can use fewer sheets than the parts' total (spaced) box area allows: once one reaches that with
        # nothing left over, the remaining orders can only tie, and ties keep the first - stop there
        bound = math.ceil(sum(min((w + sp) * (h + sp) for _r, w, h, _x, _y in it[1]) for it in groups[key])
                          / ((ux1 - ux0 + sp) * (uy1 - uy0 + sp)) - 1e-9)
        orders = _ORDERS[:1] if len(groups[key]) > 1000 else _ORDERS[:2] if len(groups[key]) > 400 else _ORDERS
        rules = ('bssf',) if len(groups[key]) > 400 else ('bssf', 'baf')
        for order in orders:
            items = sorted(groups[key], key=order)
            for rule in rules:
                packed = _pack(items, (ux0, uy0, ux1, uy1), sp, rule)
                if best is None or (len(packed[2]), packed[0]) < (len(best[2]), best[0]):
                    best = packed            # fewer parts left over, then fewer sheets; ties keep the first
                if not best[2] and best[0] <= bound:
                    break
            if not best[2] and best[0] <= bound:
                break
        shaped = [it for it in groups[key] if part_area(it[0]) < 0.97 * _bbox_area(it[0])]
        if shaped and len(groups[key]) <= TRUE_SHAPE_MAX_PARTS and (best[0] > 1 or best[2]):
            ts = _true_shape_pack(sorted(groups[key], key=_ORDERS[0]), (ux0, uy0, ux1, uy1), sp, sheet)
            if ts and (len(ts[2]), ts[0]) < (len(best[2]), best[0]):
                best = ts                       # fewer sheets with the real outlines (checked polygon by polygon)
        nbins, placed, failed = best
        for pl, bi, r, fx, fy, w, h, bx0, by0, grain in placed:
            placements.append({'id': pl.id, 'name': pl.comp.get('name', pl.id), 'sheet': first + bi,
                               'rotation': r,
                               'tx': fx - bx0, 'ty': fy - by0,  # unrounded: rounding can push a part past the usable edge
                               'bbox': [round(fx, 3), round(fy, 3), round(fx + w, 3), round(fy + h, 3)],
                               'thickness': pl.t, 'area': round(part_area(pl), 2),
                               **({'color': pl.comp['color']} if pl.comp.get('colors') else {}),
                               **({'grain_aligned': True} if grain else {})})
        unplaced.extend({'id': pl.id, 'code': 'NESTING_FAILED', 'message': f"Could not place '{pl.id}'."} for pl in failed)
        sheets.extend({'index': first + i, 'stock': stock} for i in range(nbins))

    nsheets = len(sheets)
    sheet_area = sheet['width'] * sheet['height']
    usable_area = (ux1 - ux0) * (uy1 - uy0)
    used = sum(p['area'] for p in placements)
    total = nsheets * sheet_area
    by_stock = []
    for sh in sheets:
        st = next((x for x in by_stock if x['stock'] == sh['stock']), None)
        if st is None:
            st = {'stock': sh['stock'], 'sheets': 0, 'used_area': 0.0}
            by_stock.append(st)
        st['sheets'] += 1
        st['used_area'] += sum(p['area'] for p in placements if p['sheet'] == sh['index'])
    for st in by_stock:
        st['used_area'] = round(st['used_area'], 1)
        st['efficiency_percent'] = round(100 * st['used_area'] / (st['sheets'] * sheet_area), 2)
    report = {
        'sheet': sheet,
        'sheet_count': nsheets,
        'sheets': sheets,
        'placements': placements,
        'unplaced': unplaced,
        'stats': {
            'total_material_area': round(total, 1),
            'usable_area': round(nsheets * usable_area, 1),
            'used_area': round(used, 1),
            'waste_area': round(total - used, 1),
            'waste_percent': round(100 * (total - used) / total, 2) if total else 0.0,
            'efficiency_percent': round(100 * used / total, 2) if total else 0.0,
            'usable_efficiency_percent': round(100 * used / (nsheets * usable_area), 2) if nsheets else 0.0,
            'by_stock': by_stock,
        },
    }
    report['issues'] = verify_nesting(design, report)
    return report


# part orders tried by the packer: largest area first (the original order, kept on ties), longest side, width,
# height, perimeter -- each on the part's largest allowed bounding box
_dims = lambda it: max(((o[1], o[2]) for o in it[1]), key=lambda wh: wh[0] * wh[1])
_ORDERS = (lambda it: -max(o[1] * o[2] for o in it[1]),
           lambda it: -max(max(o[1], o[2]) for o in it[1]),
           lambda it: -_dims(it)[0],
           lambda it: -_dims(it)[1],
           lambda it: -sum(_dims(it)))


TRUE_SHAPE_MAX_PARTS = 60


def _bbox_area(pl):
    x0, y0, x1, y1 = pl.bbox2d
    return (x1 - x0) * (y1 - y0)


def _smear(x, n):
    """x | x>>1 | ... | x>>(n-1) in O(log n) big-int operations."""
    out, k = x, 1
    while k < n:
        step = min(k, n - k)
        out |= out >> step
        k += step
    return out


def _raster(poly, cell, grow):
    """Rows of bitmasks covering `poly` (sheet orientation, y down) grown by `grow` mm, on a `cell` mm grid whose
    origin is the polygon's bounding-box corner minus `grow`. -> (rows, width in cells, height in cells, x0, y0)."""
    from .validation import _polygon_line_intervals
    x0, y0, x1, y1 = G.bbox(poly)
    ox, oy = x0 - grow, y0 - grow
    W, H = int(math.ceil((x1 - x0 + 2 * grow) / cell)), int(math.ceil((y1 - y0 + 2 * grow) / cell))
    n = len(poly)
    rows = []
    for j in range(H):
        ya, yb = oy + j * cell - grow, oy + (j + 1) * cell + grow       # the row band, grown vertically
        ivs = []
        for y in (ya, (ya + yb) / 2, yb):                                # scanlines through the band
            ivs += _polygon_line_intervals(poly, (0.0, y), (1.0, 0.0))
        for i in range(n):                                               # edge pieces inside the band
            (px, py), (qx, qy) = poly[i], poly[(i + 1) % n]
            if max(py, qy) < ya or min(py, qy) > yb:
                continue
            if abs(qy - py) < 1e-12:
                ivs.append((min(px, qx), max(px, qx)))
            else:
                ta, tb = sorted(((ya - py) / (qy - py), (yb - py) / (qy - py)))
                ta, tb = max(0.0, ta), min(1.0, tb)
                xs = (px + (qx - px) * ta, px + (qx - px) * tb)
                ivs.append((min(xs), max(xs)))
        mask = 0
        for a, b in ivs:
            i0 = max(0, int(math.floor((a - grow - ox) / cell)))
            i1 = min(W - 1, int(math.floor((b + grow - ox) / cell)))
            if i1 >= i0:
                mask |= ((1 << (i1 - i0 + 1)) - 1) << i0
        rows.append(mask)
    return rows, W, H, ox, oy


def _runs(mask):
    """[(start, length)] of the set bits of mask."""
    out, i = [], 0
    while mask:
        tz = (mask & -mask).bit_length() - 1
        mask >>= tz
        i += tz
        run = (~mask & (mask + 1)).bit_length() - 1
        out.append((i, run))
        mask >>= run
        i += run
    return out


def _true_shape_pack(items, usable, sp, sheet):
    """Bottom-left placement of the real outlines (grown by sp / 2) on a raster of the usable area.
    -> (sheets used, placements like _pack, failed plates) or None when the result fails the polygon check."""
    ux0, uy0, ux1, uy1 = usable
    cell = max(1.0, (ux1 - ux0) / 240.0)
    SW, SH = int((ux1 - ux0) // cell), int((uy1 - uy0) // cell)
    full = (1 << SW) - 1
    bins, placed, failed = [], [], []
    for pl, options, grain in items:
        check_budget()
        rots = sorted({o[0] % 360 for o in options} | ({(o[0] + 180) % 360 for o in options}))
        shapes = []
        for r in rots:
            poly = [transform_point(p, r, 0, 0) for p in pl.cut]
            rows, w, h, ox, oy = _raster(poly, cell, sp / 2.0)
            if w <= SW and h <= SH:
                shapes.append((r, rows, w, h, ox, oy, [(j, _runs(m)) for j, m in enumerate(rows) if m]))
        if not shapes:
            failed.append(pl)
            continue
        spot = None
        for bi in range(len(bins) + 1):
            if bi == len(bins):
                bins.append([0] * SH)
            grid = bins[bi]
            for y in range(SH):
                best_here = None
                for r, rows, w, h, ox, oy, runs in shapes:
                    if y + h > SH:
                        continue
                    blocked = 0
                    for j, rr in runs:
                        line = grid[y + j]
                        if line:
                            for a, n in rr:
                                blocked |= _smear(line >> a, n)
                    free = ~blocked & (full >> (w - 1) if w > 0 else full)
                    if free:
                        x = (free & -free).bit_length() - 1
                        if best_here is None or x < best_here[0]:
                            best_here = (x, r, rows, w, h, ox, oy)
                if best_here:
                    spot = (bi, y) + best_here
                    break
            if spot:
                break
            if not any(grid):                   # a fresh sheet did not take it: it never fits
                bins.pop()
                break
        if not spot:
            failed.append(pl)
            continue
        bi, y, x, r, rows, w, h, ox, oy = spot
        for j, m in enumerate(rows):
            bins[bi][y + j] |= m << x
        # placement in the usual form: the rotated bounding box corner lands at (fx, fy)
        bx0, by0, bx1, by1 = _rotated_bbox(pl.cut, r)
        fx, fy = ux0 + x * cell + (bx0 - ox), uy0 + y * cell + (by0 - oy)
        placed.append((pl, bi, float(r), fx, fy, bx1 - bx0, by1 - by0, bx0, by0, grain))
    # exact check on the real polygons: any overlap or spacing shortfall and the raster layout is not used
    by_sheet = {}
    for p in placed:
        by_sheet.setdefault(p[1], []).append([transform_point(q, p[2], p[3] - p[7], p[4] - p[8]) for q in p[0].cut])
    for polys in by_sheet.values():
        for i in range(len(polys)):
            if any(x < ux0 - 1e-6 or y < uy0 - 1e-6 or x > ux1 + 1e-6 or y > uy1 + 1e-6 for x, y in polys[i]):
                return None
            for j in range(i + 1, len(polys)):
                if G.polygons_overlap(polys[i], polys[j]) or G.polygon_distance(polys[i], polys[j]) < sp - 1e-3:
                    return None
    return len(bins), placed, failed


def _pack(items, usable, sp, rule):
    """MaxRects-pack items in the given order. -> (sheets used, [(plate, sheet, rot, x, y, w, h, bx0, by0, grain)],
    [plates that fit no sheet])"""
    ux0, uy0, ux1, uy1 = usable
    bins, placed, failed = [], [], []
    for pl, options, grain in items:
        check_budget()
        for bi, mr in enumerate(bins + [None]):
            if mr is None:
                mr = _MaxRects(ux0, uy0, ux1 + sp, uy1 + sp, rule)  # spacing is added to every item's size
                bins.append(mr)
            best = None
            for r, w, h, bx0, by0 in options:
                hit = mr.find(w + sp, h + sp)
                if hit and (best is None or hit[0] < best[0]):
                    best = (hit[0], hit[1], r, w, h, bx0, by0)
            if best:
                _s, (fx, fy), r, w, h, bx0, by0 = best
                mr.place(fx, fy, w + sp, h + sp)
                placed.append((pl, bi, r, fx, fy, w, h, bx0, by0, grain))
                break
        else:
            failed.append(pl)
            if bins and not any(p[1] == len(bins) - 1 for p in placed):
                bins.pop()
    return len(bins), placed, failed


def placed_geometry(design, placement, comp=None):
    """Cut outline + feature polygons of a placed part, in sheet coordinates."""
    from .model import find_component
    comp = comp if comp is not None else find_component(design, placement['id'])
    pl = Plate(design, comp)
    tf = lambda p: transform_point(p, placement['rotation'], placement['tx'], placement['ty'])
    return {'outline': [tf(p) for p in pl.cut],
            'features': [{'feature': f, 'polygon': [tf(p) for p in poly],
                          'center': tf(f['center'])} for f, poly in pl.feature_polys]}


def verify_nesting(design, report):
    """Independent check: inside usable area, no polygon overlap, spacing respected."""
    issues = []
    ux0, uy0, ux1, uy1 = report['sheet']['usable']
    sp = report['sheet']['spacing']
    kerf = design['material']['kerf']
    if report['placements'] and sp < kerf - 1e-9:
        # The saw/laser removes `kerf` of material along every cut: closer parts are cut into by their neighbour.
        issues.append({'code': 'SPACING_BELOW_KERF', 'severity': 'error', 'components': [],
                       'message': f"Part spacing {sp:g} mm is less than the {kerf:g} mm kerf: neighbouring cuts "
                                  f"would eat into each other's parts. Use spacing >= {kerf:g} mm."})
    comp_by_id = {c['id']: c for c in design['components']}
    stock_of = {s['index']: s['stock'] for s in report.get('sheets', [])}
    for p in report['placements']:
        st = stock_of.get(p['sheet'])
        key = stock_key(design, comp_by_id.get(p['id']))
        if st is not None and (st['material'], st['type'], st['thickness']) + ((st['color'],) if 'color' in st else ()) != key:
            issues.append({'code': 'MIXED_STOCK_ON_SHEET', 'severity': 'error', 'components': [p['id']],
                           'message': f"'{p['id']}' ({key[0]}, {key[2]:g} mm) is placed on sheet {p['sheet'] + 1} "
                                      f"of {st['material']} {st['thickness']:g} mm."})
    geo = {p['id']: placed_geometry(design, p, comp=comp_by_id.get(p['id']))['outline'] for p in report['placements']}
    boxes = {pid: G.bbox(poly) for pid, poly in geo.items()}
    for p in report['placements']:
        x0, y0, x1, y1 = boxes[p['id']]
        if x0 < ux0 - 1e-6 or y0 < uy0 - 1e-6 or x1 > ux1 + 1e-6 or y1 > uy1 + 1e-6:
            issues.append({'code': 'OUTSIDE_USABLE_AREA', 'severity': 'error', 'components': [p['id']],
                           'message': f"'{p['id']}' extends outside the usable sheet area."})
    by_sheet = {}
    for p in report['placements']:
        by_sheet.setdefault(p['sheet'], []).append(p['id'])
    for si, ids in by_sheet.items():
        for i, j in G.near_pairs([((boxes[pid][0], boxes[pid][1]), (boxes[pid][2], boxes[pid][3])) for pid in ids], sp):
            a, b = geo[ids[i]], geo[ids[j]]
            ba, bb = boxes[ids[i]], boxes[ids[j]]
            dx = max(0.0, ba[0] - bb[2], bb[0] - ba[2])
            dy = max(0.0, ba[1] - bb[3], bb[1] - ba[3])
            if dx * dx + dy * dy >= (sp - 1e-3) ** 2:
                continue
            if G.polygons_overlap(a, b):
                issues.append({'code': 'NESTING_OVERLAP', 'severity': 'error', 'components': [ids[i], ids[j]],
                               'message': f"'{ids[i]}' and '{ids[j]}' overlap on sheet {si + 1}."})
            elif G.polygon_distance(a, b) < sp - 1e-3:
                issues.append({'code': 'NESTING_SPACING', 'severity': 'error', 'components': [ids[i], ids[j]],
                               'message': f"'{ids[i]}' and '{ids[j]}' are closer than {sp} mm on sheet {si + 1}."})
    return issues
