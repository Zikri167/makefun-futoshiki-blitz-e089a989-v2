"""Futoshiki Blitz solver.

Each cell keeps a bitmask of the values it can still take (bit v-1 for
value v).  A work stack carries cells whose mask just shrank:

* a one-bit mask removes that value from every row/column peer;
* for a clue a < b, b keeps only values above a's smallest remaining
  value and a keeps only values below b's largest remaining value
  (that is full arc consistency for a "<" clue, and iterating it
  carries bounds along whole inequality chains).

When the stack drains, rows/columns that changed are scanned for
hidden singles (a value that fits in exactly one cell of the unit),
found with two OR-accumulators per unit.  Search then branches on
the unresolved cell with the fewest remaining values, breaking ties
toward the cell touching the most still-unresolved peers and
inequality neighbours, and tries its values least-constraining
first (the value fewest peers still allow), copying the flat mask
list per branch.  Measured on clue-minimal batches of my own, that
ordering beat plain ascending values, descending values, root
probing, and naked-pair scans.  Everything is deterministic.
"""

import os
import sys

# Per-size tables, built once and shared by every puzzle of that size:
# peers[i] = row+column mates of cell i, units = the 2N rows/columns.
_TABLES = {}


def tables(n):
    got = _TABLES.get(n)
    if got is not None:
        return got
    peers = []
    for r in range(n):
        for c in range(n):
            mates = [r * n + cc for cc in range(n) if cc != c]
            mates += [rr * n + c for rr in range(n) if rr != r]
            peers.append(tuple(mates))
    units = [tuple(r * n + c for c in range(n)) for r in range(n)]
    units += [tuple(r * n + c for r in range(n)) for c in range(n)]
    # Unit index of each cell's row and column (avoids // and % in the
    # hot loop), plus per-mask lookup tables: popcount, the mask of
    # values above the mask's minimum, and below its maximum.
    row_unit = tuple(i // n for i in range(n * n))
    col_unit = tuple(n + i % n for i in range(n * n))
    full = (1 << n) - 1
    pop = [0] * (full + 1)
    above = [0] * (full + 1)
    below = [0] * (full + 1)
    for mask in range(1, full + 1):
        pop[mask] = mask.bit_count()
        above[mask] = full ^ ((1 << (mask & -mask).bit_length()) - 1)
        below[mask] = (1 << (mask.bit_length() - 1)) - 1
    got = (tuple(peers), tuple(units), row_unit, col_unit, pop, above, below)
    _TABLES[n] = got
    return got


def solve(n, grid, clues):
    """grid: flat list of givens (0 = empty); clues: (a, b) with a < b.
    Returns the flat list of solved domain masks (each a single bit)."""
    m_cells = n * n
    full = (1 << n) - 1
    peers, units, row_unit, col_unit, pop, above, below = tables(n)

    less = [[] for _ in range(m_cells)]   # less[a] = cells that must exceed a
    more = [[] for _ in range(m_cells)]   # more[b] = cells that must stay under b
    for a, b in clues:
        less[a].append(b)
        more[b].append(a)

    # Longest inequality chain through each cell bounds its value:
    # a cell with a chain of L cells below it is at least L+1, and so on.
    lo = [1] * m_cells
    hi = [n] * m_cells
    for _ in range(n):
        moved = False
        for a, b in clues:
            if lo[b] < lo[a] + 1:
                lo[b] = lo[a] + 1
                moved = True
            if hi[a] > hi[b] - 1:
                hi[a] = hi[b] - 1
                moved = True
        if not moved:
            break

    row_used = [0] * n
    col_used = [0] * n
    for i, v in enumerate(grid):
        if v:
            bit = 1 << (v - 1)
            row_used[i // n] |= bit
            col_used[i % n] |= bit

    dom = [0] * m_cells
    for i, v in enumerate(grid):
        if v:
            dom[i] = 1 << (v - 1)
        else:
            keep = ((1 << hi[i]) - 1) ^ ((1 << (lo[i] - 1)) - 1)
            dom[i] = full & ~row_used[i // n] & ~col_used[i % n] & keep

    def propagate(dom, stack, dirty):
        """Drain the stack of shrunk cells, then hidden-single scans of
        dirty units, until nothing changes.  False on contradiction."""
        in_stack = bytearray(m_cells)
        for i in stack:
            in_stack[i] = 1
        while True:
            while stack:
                i = stack.pop()
                in_stack[i] = 0
                mask = dom[i]
                if not mask:
                    return False
                if mask & (mask - 1) == 0:
                    # Settled cell: its value leaves the row and column.
                    for p in peers[i]:
                        pm = dom[p]
                        if pm & mask:
                            nm = pm & ~mask
                            if not nm:
                                return False
                            dom[p] = nm
                            dirty[row_unit[p]] = 1
                            dirty[col_unit[p]] = 1
                            if not in_stack[p]:
                                in_stack[p] = 1
                                stack.append(p)
                # Inequality bounds from this cell's extremes.
                keep_above = above[mask]
                for j in less[i]:
                    jm = dom[j]
                    nj = jm & keep_above
                    if nj != jm:
                        if not nj:
                            return False
                        dom[j] = nj
                        dirty[row_unit[j]] = 1
                        dirty[col_unit[j]] = 1
                        if not in_stack[j]:
                            in_stack[j] = 1
                            stack.append(j)
                keep_below = below[mask]
                for j in more[i]:
                    jm = dom[j]
                    nj = jm & keep_below
                    if nj != jm:
                        if not nj:
                            return False
                        dom[j] = nj
                        dirty[row_unit[j]] = 1
                        dirty[col_unit[j]] = 1
                        if not in_stack[j]:
                            in_stack[j] = 1
                            stack.append(j)
            # Hidden singles in the units that changed since last scan.
            assigned = False
            for u in range(2 * n):
                if not dirty[u]:
                    continue
                dirty[u] = 0
                seen = 0
                twice = 0
                for i in units[u]:
                    mask = dom[i]
                    twice |= seen & mask
                    seen |= mask
                if seen != full:
                    return False
                once = seen & ~twice
                while once:
                    bit = once & -once
                    once ^= bit
                    for i in units[u]:
                        if dom[i] & bit:
                            if dom[i] != bit:
                                dom[i] = bit
                                dirty[row_unit[i]] = 1
                                dirty[col_unit[i]] = 1
                                if not in_stack[i]:
                                    in_stack[i] = 1
                                    stack.append(i)
                                assigned = True
                            break
            if not assigned:
                return True

    def search(dom):
        # Branch on the tightest unresolved cell; ties go to the cell
        # touching the most unresolved peers/neighbours (inequality
        # neighbours count double: they prune by bounds, not just by
        # removing one value).
        best_size = n + 1
        for i in range(m_cells):
            size = pop[dom[i]]
            if 1 < size < best_size:
                best_size = size
        if best_size > n:
            return dom
        best = -1
        best_deg = -1
        for i in range(m_cells):
            if pop[dom[i]] != best_size:
                continue
            deg = 0
            for p in peers[i]:
                if pop[dom[p]] > 1:
                    deg += 1
            for p in less[i]:
                if pop[dom[p]] > 1:
                    deg += 2
            for p in more[i]:
                if pop[dom[p]] > 1:
                    deg += 2
            if deg > best_deg:
                best_deg = deg
                best = i
        # Least-constraining value first: fewest peers still allow it.
        mask = dom[best]
        bits = []
        while mask:
            bit = mask & -mask
            mask ^= bit
            hits = 0
            for p in peers[best]:
                if dom[p] & bit:
                    hits += 1
            bits.append((hits, bit))
        bits.sort()
        for _, bit in bits:
            child = dom[:]
            child[best] = bit
            dirty = bytearray(2 * n)
            dirty[row_unit[best]] = 1
            dirty[col_unit[best]] = 1
            if propagate(child, [best], dirty):
                done = search(child)
                if done is not None:
                    return done
        return None

    dirty = bytearray(b"\x01") * (2 * n)
    if not propagate(dom, list(range(m_cells)), dirty):
        raise ValueError("unsolvable puzzle")
    solved = search(dom)
    if solved is None:
        raise ValueError("unsolvable puzzle")
    return solved


def run(data):
    nums = list(map(int, data.split()))
    pos = 1
    out_lines = []
    for _ in range(nums[0]):
        n = nums[pos]
        k = nums[pos + 1]
        pos += 2
        grid = nums[pos:pos + n * n]
        pos += n * n
        clues = []
        for _ in range(k):
            r1, c1, r2, c2 = nums[pos:pos + 4]
            pos += 4
            clues.append((r1 * n + c1, r2 * n + c2))
        solved = solve(n, grid, clues)
        for r in range(n):
            row = solved[r * n:(r + 1) * n]
            out_lines.append(" ".join(str(mask.bit_length()) for mask in row))
    return "\n".join(out_lines) + "\n"


def main():
    names = []
    try:
        names = [name for name in os.listdir("/input") if name.endswith(".in")]
    except OSError:
        names = []
    if names:
        name = sorted(names)[0]
        with open("/input/" + name, "rb") as fh:
            data = fh.read()
        text = run(data)
        try:
            out = open("/output/" + name[:-3] + ".out", "w")
        except OSError:
            os.makedirs("/output", exist_ok=True)
            out = open("/output/" + name[:-3] + ".out", "w")
        with out:
            out.write(text)
    else:
        sys.stdout.write(run(sys.stdin.buffer.read()))


if __name__ == "__main__":
    main()
