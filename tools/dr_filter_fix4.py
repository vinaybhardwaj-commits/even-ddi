"""fix4 item 3: drop DR stem aliases that are generic English phrases, not brands.
Rule: key has no digit, and every word of it is a dictionary word (wordfreq zipf >= 3.0, 3+ letters, plus a few joiners), so DR's product name has no
brand token of its own (a brand token is a word that is not a dictionary word) and no strength.
usage: dr_filter1.py <aliases.tsv in> <audit.tsv> <aliases.tsv out> <dropped.tsv out>"""
import sys, re, csv
from wordfreq import zipf_frequency
ZIPF = 3.0
JOIN = {"and", "or", "with", "for", "of", "the", "in", "to", "plus"}    # not "a": a lone letter is a brand initial (A-Cox, Cold Care A)
def dictword(w): return w in JOIN or (len(w) >= 3 and zipf_frequency(w, "en") >= ZIPF)    # 1-2 letters (t, ab, ac, ls) are abbreviations / brand initials
def generic_phrase(key):
    if re.search(r"\d", key): return False
    ws = re.findall(r"[a-z]+", key)
    return bool(ws) and all(dictword(w) for w in ws)
ex = {}
for r in csv.reader(open(sys.argv[2], encoding="utf-8"), delimiter="\t"):
    if len(r) >= 6: ex[r[0]] = (r[4], r[5])
fo, dr = open(sys.argv[3], "w", encoding="utf-8"), open(sys.argv[4], "w", encoding="utf-8")
dr.write("key\tkind\tmol_ids\tn_products\tdr_example_product\tdr_composition\n")
n = k = 0
for i, line in enumerate(open(sys.argv[1], encoding="utf-8")):
    r = line.rstrip("\n").split("\t")
    if i and len(r) >= 3 and generic_phrase(r[0]):
        n += 1; dr.write(line.rstrip("\n") + "\t" + "\t".join(ex.get(r[0], ("", ""))) + "\n")
    else:
        k += 1; fo.write(line)
print("dropped", n, "kept", k)
