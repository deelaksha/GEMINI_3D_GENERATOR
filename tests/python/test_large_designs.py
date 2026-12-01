"""Large designs: no practical board limit, and the checks stay fast enough for hundreds of boards."""
import itertools
import json
import random
import time

from board_engine import geometry as G
from board_engine.canvas import compile_source
from board_engine.validation import _close_pairs, _subtract, _subtract_sorted


def slats(count_a, count_b, step=21):
    length = 20 + step * max(count_a, count_b)
    return {'format': 'board-design/v1', 'product': {'name': 'slat bench'}, 'material': {'type': 'plywood', 'thickness': 6},
            'boards': [{'id': 'BASE', 'position': [0, 0, 0], 'size': [length, 6, 200]},
                       {'id': 'SLAT-A', 'position': [10, 6, 30], 'size': [6, 40, 50], 'repeat': {'count': count_a, 'step': [step, 0, 0]}},
                       {'id': 'SLAT-B', 'position': [10, 6, 120], 'size': [6, 40, 50], 'repeat': {'count': count_b, 'step': [step, 0, 0]}}],
            'connections': [{'id': 'a', 'type': 'tab_slot', 'board': 'SLAT-A', 'into': 'BASE', 'tabs': 1},
                            {'id': 'b', 'type': 'tab_slot', 'board': 'SLAT-B', 'into': 'BASE', 'tabs': 1}]}


def test_310_boards_compile_within_the_budget():
    t = time.time()
    r = compile_source(json.dumps(slats(154, 155)), run_production=False, time_budget=90)
    codes = {d['code'] for d in r['diagnostics'] if d['severity'] == 'error'}
    assert r['summary']['boards'] == 310 and r['summary']['joined'] == r['summary']['joints'] == 309
    assert not codes & {'STRUCTURE_INVALID', 'TOO_MANY_BOARDS', 'COMPILE_TIMEOUT', 'SCHEMA_ERROR'}
    assert time.time() - t < 60


def test_repeat_counts_above_200_and_the_runaway_guard():
    d = slats(2, 2)
    d['boards'][1]['repeat']['count'] = 250
    r = compile_source(json.dumps(d), run_production=False, time_budget=1)
    assert 'STRUCTURE_INVALID' not in {x['code'] for x in r['diagnostics']}
    d['boards'][1]['repeat']['count'] = 2_000_000
    t = time.time()
    r = compile_source(json.dumps(d), run_production=False)
    err = next(x for x in r['diagnostics'] if x['code'] == 'STRUCTURE_INVALID')
    assert 'more than 100,000 boards' in err['message'] and time.time() - t < 2


def test_close_pairs_finds_exactly_the_pairs_a_full_loop_needs():
    random.seed(3)
    for _ in range(300):
        polys = [[(x, y), (x + w, y), (x + w, y + h), (x, y + h)] for x, y, w, h in
                 ((random.uniform(0, 300), random.uniform(0, 100), random.uniform(1, 20), random.uniform(1, 8)) for _ in range(25))]
        gap = random.choice([0.0, 1.5, 3.0])
        box = lambda p: (min(q[0] for q in p), max(q[0] for q in p), min(q[1] for q in p), max(q[1] for q in p))
        want = [(i, j) for i, j in itertools.combinations(range(len(polys)), 2)
                if max(box(polys[j])[0] - box(polys[i])[1], box(polys[i])[0] - box(polys[j])[1],
                       box(polys[j])[2] - box(polys[i])[3], box(polys[i])[2] - box(polys[j])[3]) <= gap]
        assert _close_pairs(polys, gap) == want


def test_batch_subtraction_equals_one_at_a_time():
    random.seed(1)
    for _ in range(5000):
        xs, cur = [], random.uniform(-20, 20)
        for _ in range(random.randint(1, 4)):
            a = cur + random.uniform(0.1, 20)
            cur = a + random.uniform(0.1, 30)
            xs.append((a, cur))
        holes = [(h, h + random.uniform(0, 25)) for h in (random.uniform(-10, 210) for _ in range(random.randint(2, 12)))]
        ref = xs
        for h in holes:
            ref = _subtract(ref, [h])
        clean = lambda ivs: [(round(a, 9), round(b, 9)) for a, b in ivs if b - a > 1e-9]
        assert clean(_subtract_sorted(xs, holes)) == clean(ref)


def test_aabb_candidate_pairs_matches_brute_force():
    random.seed(11)
    for _ in range(100):
        boxes = []
        for _k in range(30):
            x0, y0, z0 = random.uniform(-50, 200), random.uniform(-50, 200), random.uniform(-50, 200)
            dx, dy, dz = random.uniform(2, 40), random.uniform(2, 40), random.uniform(2, 40)
            boxes.append(([x0, y0, z0], [x0 + dx, y0 + dy, z0 + dz]))
        pad = random.choice([0.0, 0.5, 5.0])
        want = [(i, j) for i in range(len(boxes)) for j in range(i + 1, len(boxes))
                if all(boxes[j][0][ax] <= boxes[i][1][ax] + pad and boxes[i][0][ax] <= boxes[j][1][ax] + pad for ax in range(3))]
        assert G.aabb_candidate_pairs(boxes, pad=pad) == want


def test_5000_boards_30k_lines_compiles_cleanly():
    # Build 1,000 modular 5-board bays (5,000 explicit boards, >30,000 lines of formatted JSON)
    # so both the 30k-line parser/line-indexer and 5,000-board compiler/nesting pipeline are exercised.
    boards = []
    conns = []
    for k in range(1000):
        col = k % 50
        row = k // 50
        ox = col * 100
        oz = row * 100
        b_id = f'B{k:04d}'
        l_id = f'L{k:04d}'
        r_id = f'R{k:04d}'
        t_id = f'T{k:04d}'
        k_id = f'K{k:04d}'
        boards.extend([
            {'id': b_id, 'position': [ox, 0, oz], 'size': [80, 6, 60]},
            {'id': l_id, 'position': [ox + 10, 6, oz], 'size': [6, 40, 60]},
            {'id': r_id, 'position': [ox + 64, 6, oz], 'size': [6, 40, 60]},
            {'id': t_id, 'position': [ox, 46, oz], 'size': [80, 6, 60]},
            {'id': k_id, 'position': [ox + 16, 6, oz + 54], 'size': [48, 40, 6]},
        ])
        conns.extend([
            {'id': f'J{k:04d}a', 'type': 'tab_slot', 'board': l_id, 'into': b_id, 'tabs': 1},
            {'id': f'J{k:04d}b', 'type': 'tab_slot', 'board': r_id, 'into': b_id, 'tabs': 1},
            {'id': f'J{k:04d}c', 'type': 'tab_slot', 'board': l_id, 'into': t_id, 'tabs': 1},
            {'id': f'J{k:04d}d', 'type': 'tab_slot', 'board': r_id, 'into': t_id, 'tabs': 1},
            {'id': f'J{k:04d}e', 'type': 'tab_slot', 'board': k_id, 'into': b_id, 'tabs': 1},
        ])
    src = json.dumps({'format': 'board-design/v1', 'product': {'name': '5000 board modular grid'},
                      'material': {'type': 'plywood', 'thickness': 6}, 'boards': boards, 'connections': conns}, indent=2)
    assert src.count('\n') > 30_000
    assert len(boards) == 5000
    t0 = time.time()
    r = compile_source(src, run_production=True, time_budget=90)
    elapsed = time.time() - t0
    codes = {d['code'] for d in r['diagnostics'] if d['severity'] == 'error'}
    assert not codes & {'COMPILE_TIMEOUT', 'COMPILER_ERROR', 'TOO_MANY_BOARDS', 'SCHEMA_ERROR'}
    assert r['summary']['boards'] == 5000
    assert r['summary']['joined'] == r['summary']['joints'] == 5000
    assert r['layout'] and r['layout']['nesting']['sheet_count'] > 0
    assert elapsed < 90

