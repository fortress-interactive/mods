import os
import re
import sys

SPEED = 0.7
TURN = 0.6
WEAPON_RANGE = 2.0
ASTEROIDS = 0.2
ASTEROID_SPEED = 0.4
TURN_BONUS = 0.2
BONUS_CATEGORIES = {"Fighter", "Drone", "Interceptor", "Light Warship", "Medium Warship"}
RELIST_MINABLES = True

SPEED_KEYS = {"thrust", "reverse thrust", "afterburner thrust"}
TURN_KEYS = {"turn"}
LIFETIME_MIN = 10

TOKEN = re.compile(r'"([^"]*)"|`([^`]*)`|(\S+)')

def tokens(line):
    return [a or b or c for a, b, c in TOKEN.findall(line)]

def depth(line):
    return len(line) - len(line.lstrip("\t"))

def fmt(x):
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return ("%.6g" % x)

def split_blocks(text):
    blocks, cur = [], None
    for line in text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            cur = [line]
            blocks.append(cur)
        elif cur is not None:
            cur.append(line)
    return blocks

def section_of(line):
    t = tokens(line)
    if t and t[0] == "add" and len(t) > 1:
        return "add " + t[1]
    return t[0] if t else ""

def scale_line(line, mult, integer=False):
    m = re.match(r'^(\t+(?:"[^"]+"|\S+)\s+)(-?[\d.]+)(\s*)$', line)
    if not m:
        return None
    v = float(m.group(2)) * mult
    out = str(max(1, int(round(v)))) if integer else fmt(v)
    return m.group(1) + out + m.group(3)

def process_engine_attrs(lines, attr_sections, attr_depth):
    out, sec, changed = [], "", False
    for line in lines:
        d = depth(line)
        if d == 1:
            sec = section_of(line)
        elif d == attr_depth and sec in attr_sections:
            t = tokens(line)
            if len(t) == 2:
                mult = SPEED if t[0] in SPEED_KEYS else TURN if t[0] in TURN_KEYS else None
                if mult is not None:
                    new = scale_line(line, mult)
                    if new is not None and new != line:
                        line, changed = new, True
        out.append(line)
    return out, changed

def process_weapon(lines):
    weapon = {}
    sec = ""
    for line in lines:
        d = depth(line)
        if d == 1:
            sec = section_of(line)
        elif d == 2 and sec == "weapon":
            t = tokens(line)
            if len(t) == 2 and t[0] in ("lifetime", "velocity"):
                try:
                    weapon[t[0]] = float(t[1])
                except ValueError:
                    pass
    if not weapon:
        return lines, False
    if weapon.get("lifetime") == 1 and "velocity" in weapon:
        return lines, False
    use_lifetime = weapon.get("lifetime", 0) >= LIFETIME_MIN
    out, sec, changed = [], "", False
    for line in lines:
        d = depth(line)
        if d == 1:
            sec = section_of(line)
        elif d == 2 and sec == "weapon":
            t = tokens(line)
            new = None
            if len(t) == 2:
                if t[0] == "range override":
                    new = scale_line(line, WEAPON_RANGE)
                elif use_lifetime and t[0] in ("lifetime", "random lifetime"):
                    new = scale_line(line, WEAPON_RANGE, integer=True)
                elif not use_lifetime and t[0] == "velocity":
                    new = scale_line(line, WEAPON_RANGE)
            if new is not None and new != line:
                line, changed = new, True
        out.append(line)
    return out, changed

def asteroid_block(block):
    ast, mins = [], []
    for line in block[1:]:
        if depth(line) != 1:
            continue
        t = tokens(line)
        if t and t[0] == "asteroids" and len(t) >= 4:
            count = int(float(t[2]))
            new = max(1, int(round(count * ASTEROIDS))) if count > 0 else 0
            ast.append('\tasteroids "%s" %d %s' % (t[1], new, fmt(float(t[3]) * ASTEROID_SPEED)))
        elif t and t[0] == "minables" and len(t) >= 4:
            head, _, tail = line.rstrip().rpartition(" ")
            mins.append("%s %s" % (head, fmt(float(tail) * ASTEROID_SPEED)))
    if not ast:
        return None
    out = [block[0]] + ast
    if RELIST_MINABLES:
        out += mins
    return out, sum(int(float(tokens(l)[2])) for l in block[1:]
                    if depth(l) == 1 and tokens(l)[:1] == ["asteroids"]), \
        sum(int(l.split()[-2]) for l in ast)

def ship_info(block):
    cat, hull, outs, idx, sec = None, 0.0, None, None, ""
    for i, line in enumerate(block):
        d = depth(line)
        t = tokens(line)
        if d == 1:
            sec = section_of(line)
            if sec == "outfits":
                outs = {}
        elif d == 2 and sec == "attributes":
            if t[:1] == ["category"] and len(t) == 2:
                cat = t[1]
            elif t[:1] == ["turn"] and len(t) == 2:
                hull, idx = float(t[1]), i
        elif d == 2 and sec == "add attributes":
            if t[:1] == ["turn"] and len(t) == 2:
                hull += float(t[1])
        elif d == 2 and sec == "outfits" and t:
            try:
                outs[t[0]] = outs.get(t[0], 0) + (int(float(t[1])) if len(t) > 1 else 1)
            except ValueError:
                pass
    return cat, hull, outs, idx

def effective(hull, outs, outfit_turn):
    return hull + sum(outfit_turn.get(n, 0.0) * c for n, c in (outs or {}).items())

def apply_turn_bonus(ship_index, outfit_turn):
    bases = {n: (i, b) for i, (n, p, b, c) in enumerate(ship_index) if p is None}
    info = {n: ship_info(b) for n, (i, b) in bases.items()}
    for n, (i, b) in bases.items():
        cat, hull, outs, idx = info[n]
        if cat not in BONUS_CATEGORIES:
            continue
        extra = TURN_BONUS * effective(hull, outs, outfit_turn)
        if extra <= 0:
            continue
        nb = list(b)
        if idx is not None:
            nb[idx] = '\t\t"turn" %s' % fmt(hull + extra)
        else:
            for k, line in enumerate(nb):
                if depth(line) == 1 and section_of(line) == "attributes":
                    nb.insert(k + 1, '\t\t"turn" %s' % fmt(extra))
                    break
        ship_index[i] = (n, None, nb, True)
        info[n] = ship_info(nb)
    for i, (n, p, b, c) in enumerate(ship_index):
        if p is None or p not in info:
            continue
        pcat, phull, pouts, _ = info[p]
        if pcat not in BONUS_CATEGORIES:
            continue
        cat, hull, outs, idx = ship_info(b)
        if outs is None:
            continue
        orig_parent = ship_info(bases[p][1])
        parent_eff = effective(orig_parent[1], orig_parent[2], outfit_turn)
        var_eff = effective(orig_parent[1] + hull, outs, outfit_turn)
        delta = TURN_BONUS * (var_eff - parent_eff)
        if abs(delta) > 1e-6:
            nb = list(b) + ["\tadd attributes", '\t\t"turn" %s' % fmt(delta)]
            ship_index[i] = (n, p, nb, True)

def main(data_dir, plugin_dir):
    files = []
    for root, dirs, names in os.walk(data_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("_deprecated"))
        for n in sorted(names):
            if n.endswith(".txt"):
                files.append(os.path.join(root, n))
    files.sort()

    outfits, ships, systems = [], [], []
    outfit_turn = {}
    ship_index = []
    n_ast_old = n_ast_new = 0

    for path in files:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        for block in split_blocks(text):
            head = tokens(block[0])
            kind = head[0]
            if kind == "outfit" and len(head) == 2:
                for line in block[1:]:
                    t = tokens(line)
                    if depth(line) == 1 and len(t) == 2 and t[0] == "turn":
                        try:
                            outfit_turn[head[1]] = float(t[1]) * TURN
                        except ValueError:
                            pass
                out, c1 = [], False
                for line in block[1:]:
                    t = tokens(line)
                    if depth(line) == 1 and len(t) == 2 and (t[0] in SPEED_KEYS or t[0] in TURN_KEYS):
                        mult = SPEED if t[0] in SPEED_KEYS else TURN
                        n = scale_line(line, mult)
                        if n and n != line:
                            line, c1 = n, True
                    out.append(line)
                new = [block[0]] + out
                new, c2 = process_weapon(new)
                if c1 or c2:
                    outfits.append(new)
            elif kind == "ship" and len(head) in (2, 3):
                name = head[-1]
                parent = head[1] if len(head) == 3 else None
                new, changed = process_engine_attrs(block, {"attributes", "add attributes"}, 2)
                ship_index.append((name, parent, new, changed))
            elif kind == "system":
                res = asteroid_block(block)
                if res:
                    out, old, newc = res
                    systems.append(out)
                    n_ast_old += old
                    n_ast_new += newc

    apply_turn_bonus(ship_index, outfit_turn)

    changed_names = {n for n, p, b, c in ship_index if c}
    grew = True
    while grew:
        grew = False
        for n, p, b, c in ship_index:
            if p in changed_names and n not in changed_names:
                changed_names.add(n)
                grew = True
    for n, p, b, c in ship_index:
        if n in changed_names:
            ships.append(b)

    os.makedirs(os.path.join(plugin_dir, "data"), exist_ok=True)

    def write(name, blocks):
        with open(os.path.join(plugin_dir, "data", name), "w", encoding="utf-8", newline="\n") as f:
            for b in blocks:
                f.write("\n".join(b).rstrip() + "\n\n")

    write("slower-outfits.txt", outfits)
    write("slower-ships.txt", ships)
    write("slower-systems.txt", systems)
    with open(os.path.join(plugin_dir, "plugin.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write('name "Slower Space"\n')
        f.write('about "Slower ships, tighter turning, longer weapon range and fewer asteroids. '
                'Generated by tools/generate.py; edit the multipliers at the top and rerun."\n')
        f.write('version "1.0"\n')

    print("files read:", len(files))
    print("outfits rewritten:", len(outfits))
    print("ships rewritten:", len(ships))
    print("systems rewritten:", len(systems), "| asteroids", n_ast_old, "->", n_ast_new)

if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
