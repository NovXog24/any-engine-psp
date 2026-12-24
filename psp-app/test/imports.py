#!/usr/bin/env python3
"""The import table of a PSP program (ELF before packing): every library with its functions.
A library's functions must sit in one unbroken run of stubs; when two runs overlap, the PSP links the wrong calls.
  python3 test/imports.py any_engine.elf        prints the table, exit 1 when it is broken"""
import struct, sys


def imports(path):
    d = open(path, "rb").read()
    shoff, = struct.unpack_from("<I", d, 32)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, 46)
    sec = [struct.unpack_from("<10I", d, shoff + i * shentsize) for i in range(shnum)]
    stab = sec[shstrndx][4]
    name = lambda s: d[stab + s[0]:d.index(b"\0", stab + s[0])].decode()
    by = {name(s): s for s in sec}

    def at(addr):                                   # file offset of a memory address
        for s in sec:
            if s[2] & 2 and s[1] != 8 and s[3] <= addr < s[3] + s[5]:      # allocated, not .bss
                return s[4] + addr - s[3]
        raise ValueError("address %08X is in no section" % addr)
    out = []
    ls = by[".lib.stub"]
    for o in range(ls[4], ls[4] + ls[5], 20):
        pname, _, _, _, nfun, pnid, pstub = struct.unpack_from("<IIBBHII", d, o)   # name, flags, size, variables, functions, ids, stubs
        p = at(pname)
        lib = d[p:d.index(b"\0", p)].decode()
        nids = list(struct.unpack_from("<%dI" % nfun, d, at(pnid))) if nfun else []
        out.append((lib, pstub, nfun, nids))
    return out


def problems(table):
    bad = []
    runs = sorted((stub, stub + 8 * n, lib) for lib, stub, n, _ in table if n)
    for (a0, a1, la), (b0, b1, lb) in zip(runs, runs[1:]):
        if b0 < a1:
            bad.append("%s and %s share stubs" % (la, lb))
    names = [lib for lib, _, _, _ in table]
    bad += ["%s is imported twice" % n for n in sorted(set(names)) if names.count(n) > 1]
    return bad


if __name__ == "__main__":
    t = imports(sys.argv[1])
    for lib, stub, n, nids in t:
        print("%-28s %2d functions at %08X  %s" % (lib, n, stub, " ".join("%08X" % x for x in nids[:4]) + (" ..." if n > 4 else "")))
    bad = problems(t)
    print("import table:", "; ".join(bad) if bad else "OK")
    sys.exit(1 if bad else 0)
