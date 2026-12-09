import json, re, struct, os
bron = json.load(open("i18n/teksten.json", encoding="utf-8"))
patroon = re.compile(r"%(\([a-z]+\))?[-0-9]*[sd]")
def plekken(s):
    m = patroon.findall(s)
    benoemd = sorted(x for x in m if x)
    return benoemd if benoemd else len(patroon.findall(s))
def schrijf_mo(pad, paren):
    paren = sorted(paren.items())
    ids = b"".join(k.encode() + b"\0" for k, _ in paren)
    strs = b"".join(v.encode() + b"\0" for _, v in paren)
    n = len(paren); kop = 7 * 4
    o_tabel = kop; t_tabel = o_tabel + n * 8; begin = t_tabel + n * 8
    offs = []; p = 0
    for k, _ in paren:
        offs.append((len(k.encode()), begin + p)); p += len(k.encode()) + 1
    tofs = []; q = 0; begin2 = begin + len(ids)
    for _, v in paren:
        tofs.append((len(v.encode()), begin2 + q)); q += len(v.encode()) + 1
    data = struct.pack("Iiiiiii", 0x950412de, 0, n, o_tabel, t_tabel, 0, 0)
    for l, o in offs: data += struct.pack("ii", l, o)
    for l, o in tofs: data += struct.pack("ii", l, o)
    open(pad, "wb").write(data + ids + strs)
fouten = 0
for taal in ("en", "ar"):
    vert = json.load(open("i18n/%s.json" % taal, encoding="utf-8"))
    assert len(vert) == len(bron), (taal, len(vert), len(bron))
    paren = {"": "Content-Type: text/plain; charset=UTF-8\nLanguage: %s\n" % taal}
    po = ['msgid ""', 'msgstr ""', '"Content-Type: text/plain; charset=UTF-8\\n"', '"Language: %s\\n"' % taal, ""]
    for nl, x in zip(bron, vert):
        if plekken(nl) != plekken(x):
            print("FOUT", taal, repr(nl), "->", repr(x)); fouten += 1
        paren[nl] = x
        po += ["msgid " + json.dumps(nl, ensure_ascii=False), "msgstr " + json.dumps(x, ensure_ascii=False), ""]
    map_ = "addon/locale/%s/LC_MESSAGES" % taal
    os.makedirs(map_, exist_ok=True)
    schrijf_mo(map_ + "/nvda.mo", paren)
    open(map_ + "/nvda.po", "w", encoding="utf-8").write("\n".join(po))
print("klaar, fouten:", fouten)
