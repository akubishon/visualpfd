#!/usr/bin/env python3
"""
Past het ITM-rekenblad (ITM-rekenblad-CoolProp-met-PFD.xlsx) aan op de nieuwe ITM-kring:

    De luchtkoelers AK zitten direct op de ITM: ITM → A → XV-201 → AK → B → ITM.
    E-201 is een tussenstuk dat driewegklep XV-201 bijschakelt (E-201!C15 = Ja/Nee):
    aan:  A1 → E-201 → A2, terug vóór AK;   uit: omloop A0 direct naar AK.   A0 + A2 → A3 → AK.

Eenmalige omzetting voor werkmappen met de oude serieschakeling ITM → E-201 → AK → ITM. Het script werkt
rechtstreeks op de XML in het xlsx-bestand, zodat de tekenlaag (PFD-blad) en de koppeling met de CoolProp-add-in
behouden blijven (openpyxl zou de tekening weggooien). Het controleert eerst of de werkmap de verwachte opbouw heeft
en stopt met een melding als dat niet zo is. Excel rekent bij het openen alles opnieuw uit (Ctrl+Alt+F9 kan ook).

Gebruik (vanuit de repo-root):

    pip install lxml
    python docs/pfd/pas_rekenblad_aan.py docs/pfd/ITM-rekenblad-CoolProp-met-PFD.xlsx nieuw.xlsx
"""
import copy
import re
import sys
import zipfile

from lxml import etree

M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
DA = "http://schemas.openxmlformats.org/drawingml/2006/main"
q = lambda ns, tag: f"{{{ns}}}{tag}"
EMU = 9525                                   # EMU per pixel (96 dpi)


# ---------------------------------------------------------------- werkblad-hulp
def kolom_nr(kol):
    n = 0
    for ch in kol:
        n = n * 26 + ord(ch) - 64
    return n


def splits(ref):
    m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
    return m[1], int(m[2])


class Blad:
    def __init__(self, xml):
        self.root = etree.fromstring(xml)
        self.data = self.root.find(q(M, "sheetData"))

    def rij(self, r, maak=True):
        for el in self.data.findall(q(M, "row")):
            nr = int(el.get("r"))
            if nr == r:
                return el
            if nr > r:
                if not maak:
                    return None
                nieuw = etree.Element(q(M, "row"), r=str(r))
                el.addprevious(nieuw)
                return nieuw
        if not maak:
            return None
        nieuw = etree.SubElement(self.data, q(M, "row"), r=str(r))
        return nieuw

    def cel(self, ref, maak=True):
        kol, r = splits(ref)
        rij = self.rij(r, maak)
        if rij is None:
            return None
        for c in rij.findall(q(M, "c")):
            k, _ = splits(c.get("r"))
            if c.get("r") == ref:
                return c
            if kolom_nr(k) > kolom_nr(kol):
                if not maak:
                    return None
                nieuw = etree.Element(q(M, "c"), r=ref)
                c.addprevious(nieuw)
                return nieuw
        if not maak:
            return None
        return etree.SubElement(rij, q(M, "c"), r=ref)

    def formule_van(self, ref):
        c = self.cel(ref, maak=False)
        f = c.find(q(M, "f")) if c is not None else None
        return f.text if f is not None else None

    def _leeg(self, c, stijl):
        s = c.get("s")
        for kind in list(c):
            c.remove(kind)
        for a in ("t", "s"):
            c.attrib.pop(a, None)
        if stijl is not None:
            c.set("s", str(stijl))
        elif s is not None:
            c.set("s", s)

    def formule(self, ref, formule, waarde, soort="n", stijl=None):
        c = self.cel(ref)
        self._leeg(c, stijl)
        if soort == "str":
            c.set("t", "str")
        elif soort == "b":
            c.set("t", "b")
        etree.SubElement(c, q(M, "f")).text = formule
        v = etree.SubElement(c, q(M, "v"))
        v.text = ("1" if waarde else "0") if soort == "b" else (str(waarde) if soort == "str" else repr(float(waarde)))

    def tekst(self, ref, tekst, stijl=None):
        c = self.cel(ref)
        self._leeg(c, stijl)
        c.set("t", "inlineStr")
        t = etree.SubElement(etree.SubElement(c, q(M, "is")), q(M, "t"))
        t.text = tekst
        if tekst != tekst.strip():
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

    def getal(self, ref, waarde, stijl=None):
        c = self.cel(ref)
        self._leeg(c, stijl)
        etree.SubElement(c, q(M, "v")).text = repr(float(waarde))

    def stijl(self, ref):
        c = self.cel(ref, maak=False)
        return c.get("s") if c is not None else None

    def kopieer_stijlen(self, van_rij, naar_rij):
        """Lege cellen met dezelfde opmaak als een bestaande rij (voor nieuwe rijen)."""
        bron = self.rij(van_rij, maak=False)
        for c in bron.findall(q(M, "c")):
            k, _ = splits(c.get("r"))
            doel = self.cel(f"{k}{naar_rij}")
            if c.get("s") is not None and doel.get("s") is None:
                doel.set("s", c.get("s"))
        for a in ("spans", "ht", "customHeight"):
            if bron.get(a) is not None:
                self.rij(naar_rij).set(a, bron.get(a))

    def samenvoegen(self, bereik):
        mc = self.root.find(q(M, "mergeCells"))
        if mc is None:
            mc = etree.Element(q(M, "mergeCells"))
            self.data.addnext(mc)
        if bereik not in [m.get("ref") for m in mc]:
            etree.SubElement(mc, q(M, "mergeCell"), ref=bereik)
        mc.set("count", str(len(mc)))

    def lijstvalidatie(self, ref, waarden):
        dvs = self.root.find(q(M, "dataValidations"))
        if dvs is None:
            dvs = etree.Element(q(M, "dataValidations"))
            na = self.root.find(q(M, "mergeCells"))
            (na if na is not None else self.data).addnext(dvs)
        for dv in dvs:
            if dv.get("sqref") == ref:
                dvs.remove(dv)
        dv = etree.SubElement(dvs, q(M, "dataValidation"), type="list", allowBlank="1", showInputMessage="1",
                              showErrorMessage="1", sqref=ref)
        etree.SubElement(dv, q(M, "formula1")).text = '"' + ",".join(waarden) + '"'
        dvs.set("count", str(len(dvs)))

    def dimensie(self, bereik):
        d = self.root.find(q(M, "dimension"))
        if d is not None:
            d.set("ref", bereik)

    def xml(self):
        return etree.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True)


def verwacht(blad, ref, tekst_of_formule, gedeeld=None):
    """Controleer dat de werkmap nog de verwachte opbouw heeft, anders stoppen."""
    c = blad.cel(ref, maak=False)
    assert c is not None, f"{ref} ontbreekt"
    f = c.find(q(M, "f"))
    if f is not None:
        assert tekst_of_formule in f.text, f"{ref}: formule {f.text!r}, verwacht {tekst_of_formule!r}"
        return
    if c.get("t") == "s":
        waarde = gedeeld[int(c.find(q(M, "v")).text)]
    elif c.get("t") == "inlineStr":
        waarde = "".join(c.find(q(M, "is")).itertext())
    else:
        waarde = c.find(q(M, "v")).text
    assert tekst_of_formule in waarde, f"{ref}: {waarde!r}, verwacht {tekst_of_formule!r}"


# ---------------------------------------------------------------- tekst zoals de Excel-formules hem maken
def xl_tekst(x):
    """Getal naar tekst zoals Excel het in een tekstformule zet (algemene notatie), met decimale komma."""
    if abs(x - round(x)) < 1e-9:
        s = str(int(round(x)))
    else:
        s = repr(float(x))
    return s.replace(".", ",")


def label_waarden(naam, T, p, m, regels=2):
    t = xl_tekst(round(T, 1)) + " °C"
    pp = xl_tekst(round(p, 2)) + " barg"
    mm = f"{m:.1f}".replace(".", ",") + " kg/h"
    if regels == 3:
        return f"{naam}\n{t} · {pp}\n{mm}"
    return f"{naam}\n{t} · {pp} · {mm}"


def label_formule(naam, rij, regels=2):
    """Zelfde opbouw als de bestaande labelformules op het PFD-blad (B68:B109)."""
    T = (f'IFERROR(IF(ISNUMBER(Stromen!C{rij}),SUBSTITUTE(ROUND(Stromen!C{rij},1),MID(1/2,2,1),",")&" °C","—"),"—")')
    p = (f'IFERROR(IF(ISNUMBER(Stromen!D{rij}),SUBSTITUTE(ROUND(Stromen!D{rij},2),MID(1/2,2,1),",")&" barg","—"),"—")')
    m = (f'IFERROR(IF(ISNUMBER(Stromen!F{rij}),SUBSTITUTE(FIXED(Stromen!F{rij},1,TRUE),MID(1/2,2,1),",")&" kg/h","—"),"—")')
    scheiding = '&CHAR(10)&' if regels == 3 else '&" · "&'
    return f'"{naam}"&CHAR(10)&{T}&" · "&{p}{scheiding}{m}'


# ---------------------------------------------------------------- tekening
def emu(px):
    return str(int(round(px * EMU)))


class Tekening:
    def __init__(self, xml):
        self.root = etree.fromstring(xml)
        self.anker = {}
        for a in self.root:
            pr = a.find(f".//{q(XDR, 'cNvPr')}")
            self.anker[int(pr.get("id"))] = a
        self.volgend = max(self.anker) + 1
        self.lijn_sjabloon = copy.deepcopy(self.anker[44])
        self.label_sjabloon = copy.deepcopy(self.anker[45])
        self.tekst_sjabloon = copy.deepcopy(self.anker[70])     # apparaatnaam, vet
        self.sub_sjabloon = copy.deepcopy(self.anker[166])      # waarde onder apparaat, grijs

    def _nieuw_id(self, anker, naam):
        pr = anker.find(f".//{q(XDR, 'cNvPr')}")
        nr = self.volgend
        self.volgend += 1
        pr.set("id", str(nr))
        pr.set("name", f"{naam} ({nr})")
        return nr

    @staticmethod
    def _plaats(anker, x, y, w, h):
        pos, ext = anker.find(q(XDR, "pos")), anker.find(q(XDR, "ext"))
        pos.set("x", emu(x)), pos.set("y", emu(y))
        ext.set("cx", emu(w)), ext.set("cy", emu(h))
        xfrm = anker.find(f".//{q(DA, 'xfrm')}")
        xfrm.find(q(DA, "off")).set("x", emu(x)), xfrm.find(q(DA, "off")).set("y", emu(y))
        xfrm.find(q(DA, "ext")).set("cx", emu(w)), xfrm.find(q(DA, "ext")).set("cy", emu(h))

    def positie(self, nr):
        pos, ext = self.anker[nr].find(q(XDR, "pos")), self.anker[nr].find(q(XDR, "ext"))
        return (int(pos.get("x")) / EMU, int(pos.get("y")) / EMU, int(ext.get("cx")) / EMU, int(ext.get("cy")) / EMU)

    def verschuif(self, nr, dx=0.0, dy=0.0):
        x, y, w, h = self.positie(nr)
        self._plaats(self.anker[nr], x + dx, y + dy, w, h)

    def zet(self, nr, x, y, w=None, h=None):
        _, _, w0, h0 = self.positie(nr)
        self._plaats(self.anker[nr], x, y, w0 if w is None else w, h0 if h is None else h)

    def lijn(self, punten, nr=None, naam="Leiding", pijl=True):
        """Leiding als polyline door punten (px). Bestaand nummer → vervangen, anders nieuw."""
        anker = self.anker[nr] if nr is not None else copy.deepcopy(self.lijn_sjabloon)
        xs, ys = [p[0] for p in punten], [p[1] for p in punten]
        x0, y0 = min(xs) - 1, min(ys) - 1
        w, h = max(xs) - x0 + 1, max(ys) - y0 + 1
        self._plaats(anker, x0, y0, w, h)
        pad = anker.find(f".//{q(DA, 'path')}")
        pad.set("w", emu(w)), pad.set("h", emu(h))
        for kind in list(pad):
            pad.remove(kind)
        for k, (x, y) in enumerate(punten):
            stap = etree.SubElement(pad, q(DA, "moveTo" if k == 0 else "lnTo"))
            etree.SubElement(stap, q(DA, "pt"), x=emu(x - x0), y=emu(y - y0))
        ln = anker.find(f".//{q(DA, 'ln')}")
        staart = ln.find(q(DA, "tailEnd"))
        if not pijl and staart is not None:
            ln.remove(staart)
        if nr is None:
            nr = self._nieuw_id(anker, naam)
            self.anker[nr] = anker
        return anker

    @staticmethod
    def _tekst(anker, regels, groottes=None, uitlijning=None):
        body = anker.find(f".//{q(XDR, 'txBody')}")
        alinea = body.findall(q(DA, "p"))
        sjabloon = [copy.deepcopy(p) for p in alinea]
        for p in alinea:
            body.remove(p)
        for k, regel in enumerate(regels):
            p = copy.deepcopy(sjabloon[min(k, len(sjabloon) - 1)])
            p.find(f".//{q(DA, 't')}").text = regel
            if groottes:
                p.find(f".//{q(DA, 'rPr')}").set("sz", str(groottes[min(k, len(groottes) - 1)]))
            if uitlijning:
                p.find(f".//{q(DA, 'pPr')}").set("algn", uitlijning)
            body.append(p)

    def label(self, x, y, w, h, koppeling, regels, nr=None, naam="Label", uitlijning=None):
        """Stroomlabel gekoppeld aan een cel (textlink). Eerste regel = naam (8,25 pt), rest 7,75 pt."""
        anker = self.anker[nr] if nr is not None else copy.deepcopy(self.label_sjabloon)
        self._plaats(anker, x, y, w, h)
        anker.find(q(XDR, "sp")).set("textlink", koppeling)
        self._tekst(anker, regels, [825] + [775] * (len(regels) - 1), uitlijning)
        if nr is None:
            nr = self._nieuw_id(anker, naam)
            self.anker[nr] = anker
        return anker

    def tekstvak(self, x, y, w, h, tekst, sjabloon, naam, koppeling=None, uitlijning=None):
        anker = copy.deepcopy(sjabloon)
        self._plaats(anker, x, y, w, h)
        sp = anker.find(q(XDR, "sp"))
        if koppeling:
            sp.set("textlink", koppeling)
        else:
            sp.attrib.pop("textlink", None)
        self._tekst(anker, [tekst], uitlijning=uitlijning)
        nr = self._nieuw_id(anker, naam)
        self.anker[nr] = anker
        return anker

    def vorm(self, x, y, w, h, paden, naam, vulling="FFFFFF", lijn="000000", dikte=19050, prst=None):
        """Eigen vorm (custGeom) uit gesloten paden in px t.o.v. linksboven, of een standaardvorm (prst)."""
        anker = copy.deepcopy(self.lijn_sjabloon)
        self._plaats(anker, x, y, w, h)
        spPr = anker.find(f".//{q(XDR, 'spPr')}")
        geom = spPr.find(q(DA, "custGeom"))
        if prst:
            nieuw = etree.Element(q(DA, "prstGeom"), prst=prst)
            etree.SubElement(nieuw, q(DA, "avLst"))
            geom.addprevious(nieuw)
            spPr.remove(geom)
        else:
            pl = geom.find(q(DA, "pathLst"))
            for kind in list(pl):
                pl.remove(kind)
            pad = etree.SubElement(pl, q(DA, "path"), w=emu(w), h=emu(h), fill="norm", stroke="1")
            for punten in paden:
                for k, (px, py) in enumerate(punten):
                    stap = etree.SubElement(pad, q(DA, "moveTo" if k == 0 else "lnTo"))
                    etree.SubElement(stap, q(DA, "pt"), x=emu(px), y=emu(py))
                etree.SubElement(pad, q(DA, "close"))
        vul = spPr.find(q(DA, "noFill"))
        nieuw_vul = etree.Element(q(DA, "solidFill"))
        etree.SubElement(nieuw_vul, q(DA, "srgbClr"), val=vulling)
        vul.addprevious(nieuw_vul)
        spPr.remove(vul)
        ln = spPr.find(q(DA, "ln"))
        ln.set("w", str(dikte))
        ln.find(f".//{q(DA, 'srgbClr')}").set("val", lijn)
        staart = ln.find(q(DA, "tailEnd"))
        if staart is not None:
            ln.remove(staart)
        nr = self._nieuw_id(anker, naam)
        self.anker[nr] = anker
        return anker

    def voeg_in_na(self, na_nr, ankers):
        ref = self.anker[na_nr]
        for a in ankers:
            ref.addnext(a)
            ref = a

    def xml(self):
        return etree.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True)


# ---------------------------------------------------------------- de aanpassing
def pas_aan(bron, doel):
    zin = zipfile.ZipFile(bron)
    delen = {n: zin.read(n) for n in zin.namelist()}
    wb = delen["xl/workbook.xml"].decode("utf-8")

    # bladnaam → bestand
    rels = dict(re.findall(r'Id="(rId\d+)"[^>]*Target="([^"]+)"', delen["xl/_rels/workbook.xml.rels"].decode()))
    rels.update({k: v for v, k in re.findall(r'Target="([^"]+)"[^>]*Id="(rId\d+)"',
                                                delen["xl/_rels/workbook.xml.rels"].decode())})
    bladen = {naam: "xl/" + rels[rid] for naam, rid in re.findall(r'<sheet name="([^"]+)" sheetId="\d+" r:id="(rId\d+)"', wb)}
    B = {naam: Blad(delen[pad]) for naam, pad in bladen.items()}
    ss = etree.fromstring(delen["xl/sharedStrings.xml"])
    gedeeld = ["".join(si.itertext()) for si in ss.findall(q(M, "si"))]

    # ---- controles: dit is de verwachte versie van het rekenblad
    e201, ak, itm, st, pfd = B["E-201"], B["AK"], B["ITM"], B["Stromen"], B["PFD"]
    verwacht(e201, "A18", "A", gedeeld), verwacht(e201, "F18", "ITM_units*ITM_m_unit")
    verwacht(e201, "C19", "A_T_C-E201_Q/"), verwacht(e201, "A14", "TW-waterdruk", gedeeld)
    assert e201.cel("C15", maak=False) is None and e201.cel("A22", maak=False) is None, "E-201: rij 15/22 niet leeg"
    verwacht(ak, "A14", "A2", gedeeld), verwacht(ak, "C15", "A2_T_C-AK_actueel")
    verwacht(itm, "A26", "A", gedeeld), verwacht(itm, "C26", "A_T_C")
    for r, s in ((22, "A"), (23, "A2"), (24, "B"), (25, "TW1"), (34, "R8")):
        verwacht(st, f"A{r}", s, gedeeld)
    verwacht(st, "A36", "Debieten gelden", gedeeld)
    assert st.rij(35, maak=False) is None and st.rij(37, maak=False) is None
    verwacht(pfd, "A75", "A"), verwacht(pfd, "A76", "A2"), verwacht(pfd, "A77", "B"), verwacht(pfd, "A109", "V-102")
    assert pfd.rij(110, maak=False) is None

    waarde = lambda blad, ref: float(blad.cel(ref).find(q(M, "v")).text)
    T_A, p_A, rho, m_A = (waarde(e201, r) for r in ("C18", "D18", "E18", "F18"))
    T_A2, T_B = waarde(e201, "C19"), waarde(ak, "C15")
    V = m_A / rho

    # ---- ITM: A is de uitlaat van het ITM-koelcircuit (naar XV-201) en heeft hier zijn bron
    itm.formule("C26", "ITM_T", T_A)
    itm.formule("D26", "ITM_p", p_A)
    itm.formule("E26", "ITM_rho", rho)
    itm.formule("F26", "ITM_units*ITM_m_unit", m_A)
    itm.formule("G26", "A_m_kg_h/A_rho_kg_m3", V)

    # ---- E-201: schakelaar XV-201, A1 erin, A2 eruit, omloop A0
    e201.tekst("A1", "E-201 | Bij te schakelen tussenstuk: ITM-koelcircuit → TW")
    e201.tekst("A15", "XV-201 · E-201 bijgeschakeld", e201.stijl("A6"))
    e201.tekst("B15", "keuze", e201.stijl("B6"))
    e201.tekst("C15", "Ja", e201.stijl("C6"))
    e201.tekst("D15", "Ja: XV-201 stuurt het ITM-koelmiddel eerst door E-201 (A1 → A2) en dan naar de luchtkoelers. "
                      "Nee: omloop A0, alle ITM-warmte via AK.", e201.stijl("D14"))
    for k in "EFGHI":
        e201.cel(f"{k}15").set("s", e201.stijl(f"{k}14") or "10")
    e201.samenvoegen("D15:I15")
    e201.rij(15).set("ht", "30.75"), e201.rij(15).set("customHeight", "1")
    e201.lijstvalidatie("C15", ["Ja", "Nee"])
    e201.formule("C8", "IF(A1_T_C-TW1_T_C+0.000001<E201_dT_min,0,MAX(0,(A1_m_kg_h/3600)*ITM_cp*(A1_T_C-TW3_T_C-E201_dT_min)))",
                 waarde(e201, "C8"))
    e201.formule("C10", "(A1_m_kg_h/3600)*ITM_cp*(A1_T_C-A2_T_C)", waarde(e201, "C10"))
    e201.formule("C13", "MIN(A1_T_C-TW1_T_C,A2_T_C-TW3_T_C)", waarde(e201, "C13"))
    e201.tekst("A18", "A1")
    e201.formule("C18", "A_T_C", T_A)
    e201.formule("D18", "A_p_barg", p_A)
    e201.formule("E18", "A_rho_kg_m3", rho)
    e201.formule("F18", 'IF(E201_aan="Ja",A_m_kg_h,0)', m_A)
    e201.formule("G18", "A1_m_kg_h/A1_rho_kg_m3", V)
    e201.formule("C19", "IF(A1_m_kg_h=0,A1_T_C,A1_T_C-E201_Q/((A1_m_kg_h/3600)*ITM_cp))", T_A2)
    e201.formule("D19", "A1_p_barg", p_A)
    e201.formule("E19", "A1_rho_kg_m3", rho)
    e201.formule("F19", "A1_m_kg_h", m_A)
    e201.kopieer_stijlen(18, 22)
    e201.tekst("A22", "A0 · omloop")
    e201.tekst("B22", "Water/DTX", e201.stijl("B18"))
    e201.formule("C22", "A_T_C", T_A, stijl=e201.stijl("C18"))
    e201.formule("D22", "A_p_barg", p_A, stijl=e201.stijl("D18"))
    e201.formule("E22", "A_rho_kg_m3", rho, stijl=e201.stijl("E18"))
    e201.formule("F22", "A_m_kg_h-A1_m_kg_h", 0.0, stijl=e201.stijl("F18"))
    e201.formule("G22", "A0_m_kg_h/A0_rho_kg_m3", 0.0, stijl=e201.stijl("G18"))
    e201.tekst("H22", "—", e201.stijl("H18"))
    e201.tekst("I22", "—", e201.stijl("I18"))

    # ---- AK: direct op de ITM; in = A3 (A0 en A2 samen), uit = B
    ak.tekst("A1", "AK | Luchtkoelers direct op de ITM")
    ak.tekst("D6", "Zit in elke ITM-unit: ontworpen op de volle ITM-warmte (ook met E-201 uit).", ak.stijl("D6"))
    ak.tekst("A11", "Elke ITM-unit heeft zijn eigen luchtkoeler; in het PFD staat AK apart getekend om te laten zien dat die "
                    "koeling al loopt: ITM → A → XV-201 → AK → B → ITM. Met E-201 bijgeschakeld (E-201!C15) neemt E-201 het "
                    "debiet af om warmte terug te winnen en komt het koelmiddel via A2 terug; anders via de omloop A0.",
             ak.stijl("D9"))
    for k in "BCDEFGHI":
        ak.cel(f"{k}11").set("s", "10")
    ak.samenvoegen("A11:I11")
    ak.rij(11).set("ht", "46.5"), ak.rij(11).set("customHeight", "1")
    ak.tekst("A14", "A3")
    ak.formule("C14", "IF(A_m_kg_h=0,A_T_C,(A0_m_kg_h*A_T_C+A2_m_kg_h*A2_T_C)/A_m_kg_h)", T_A2)
    ak.formule("D14", "A_p_barg", p_A)
    ak.formule("E14", "A_rho_kg_m3", rho)
    ak.formule("F14", "A_m_kg_h", m_A)
    ak.formule("G14", "A3_m_kg_h/A3_rho_kg_m3", V)
    ak.formule("C15", "IF(A_m_kg_h=0,A3_T_C,A3_T_C-AK_actueel/((A_m_kg_h/3600)*ITM_cp))", T_B)

    # ---- Stromen: A, A0, A1, A2, A3, B; de rest schuift drie rijen op
    rij_naar = {22: 22, 23: 25, 24: 27}
    rij_naar.update({r: r + 3 for r in range(25, 37)})
    rijen = {int(r.get("r")): r for r in st.data.findall(q(M, "row"))}
    for oud in sorted((r for r in rijen if r >= 23), reverse=True):
        el = rijen[oud]
        nieuw = rij_naar[oud]
        el.set("r", str(nieuw))
        for c in el.findall(q(M, "c")):
            k, _ = splits(c.get("r"))
            c.set("r", f"{k}{nieuw}")
    rijen_gesorteerd = sorted(st.data.findall(q(M, "row")), key=lambda el: int(el.get("r")))
    for el in rijen_gesorteerd:
        st.data.remove(el)
        st.data.append(el)
    mc = st.root.find(q(M, "mergeCells"))
    for m in mc:
        if m.get("ref") == "A36:I36":
            m.set("ref", "A39:I39")
    st.dimensie("A1:I39")
    for r, naam, m in ((23, "A0", 0.0), (24, "A1", m_A), (26, "A3", m_A)):
        st.kopieer_stijlen(22, r)
        st.tekst(f"A{r}", naam, st.stijl("A22"))
        st.tekst(f"B{r}", "Water/DTX", st.stijl("B22"))
        T = T_A2 if naam == "A3" else T_A
        for k, veld, w in (("C", "T_C", T), ("D", "p_barg", p_A), ("E", "rho_kg_m3", rho), ("F", "m_kg_h", m),
                           ("G", "V_m3_h", m / rho)):
            st.formule(f"{k}{r}", f"{naam}_{veld}", w, stijl=st.stijl(f"{k}22"))
        st.tekst(f"H{r}", "—", st.stijl("H22"))
        st.tekst(f"I{r}", "—", st.stijl("I22"))

    # ---- PFD-blad: verwijzingen naar Stromen mee laten schuiven en nieuwe labelcellen
    def schuif(tekst):
        return re.sub(r"Stromen!([A-Z]+)(\d+)", lambda m: f"Stromen!{m[1]}{rij_naar.get(int(m[2]), int(m[2]))}", tekst)

    for rij in pfd.data.findall(q(M, "row")):
        for c in rij.findall(q(M, "c")):
            f = c.find(q(M, "f"))
            if f is not None and "Stromen!" in f.text:
                f.text = schuif(f.text)
            if c.get("t") == "inlineStr" and "Stromen!" in "".join(c.itertext()):
                t = c.find(f".//{q(M, 't')}")
                t.text = schuif(t.text)
    labels = {   # rij: (naam, stroomrij, regels, cache)
        75: ("A", 22, 3, label_waarden("A", T_A, p_A, m_A, 3)),
        110: ("A0", 23, 3, label_waarden("A0", T_A, p_A, 0.0, 3)),
        111: ("A1", 24, 3, label_waarden("A1", T_A, p_A, m_A, 3)),
        112: ("A3", 26, 3, label_waarden("A3", T_A2, p_A, m_A, 3)),
    }
    for r, (naam, sr, regels, cache) in labels.items():
        pfd.tekst(f"A{r}", naam)
        pfd.formule(f"B{r}", label_formule(naam, sr, regels), cache, soort="str")
        pfd.tekst(f"C{r}", f"Stromen!C{sr}, Stromen!D{sr}, Stromen!F{sr}")
    status = "Driewegklep · E-201 aan"
    pfd.tekst("A113", "XV-201")
    pfd.formule("B113", 'IF(E201_aan="Ja","Driewegklep · E-201 aan","Driewegklep · E-201 uit, omloop A0")', status,
                soort="str")
    pfd.tekst("C113", "'E-201'!C15")
    pfd.dimensie("A2:I113")

    # ---- Overzicht, Start, Opstelling: teksten
    ov = B["Overzicht"]
    ov.formule("D10", '"E-201 → TW → E-206. E-201 "&IF(E201_aan="Ja","bijgeschakeld (XV-201).","uit: omloop A0.")',
               "E-201 → TW → E-206. E-201 bijgeschakeld (XV-201).", soort="str")
    ov.tekst("D12", "AK zit direct op de ITM en voert af wat E-201 niet afneemt.", ov.stijl("D12"))
    ov.rij(35).set("ht", "46.5"), ov.rij(35).set("customHeight", "1")
    ov.tekst("A35", "Route: ITM → XV-201 → AK → ITM is de basiskoeling. Met E-201 bijgeschakeld (E-201!C15) stroomt het "
                    "ITM-koelmiddel eerst door E-201 → TW → E-206 / WP-202 → E-205 → industrie; AK voert de rest af. "
                    "Stroomwaarden worden per aansluiting zichtbaar herhaald vanuit benoemde broncellen.", ov.stijl("A35"))
    start = B["Start"]
    verwacht(start, "A7", "Schakel ITM-modules", gedeeld)
    oud = gedeeld[int(start.cel("A7").find(q(M, "v")).text)]
    start.tekst("A7", oud.rstrip() + " Zet E-201 bij of af op E-201 (XV-201); de luchtkoelers AK zitten direct op de ITM.",
                start.stijl("A7"))
    op = B["Opstelling"]
    verwacht(op, "A6", "E-201", gedeeld), verwacht(op, "A7", "AK", gedeeld)
    assert op.rij(15, maak=False) is None
    op.tekst("C6", "Per module; bij te schakelen met XV-201")
    op.tekst("C7", "Per module, direct op de ITM")
    op.tekst("A15", "XV-201 · driewegklep")
    op.getal("B15", 8)
    op.tekst("C15", "Per module: E-201 bij of af (omloop A0)")
    op.rij(15).set("spans", "1:9")

    # ---- tekening op het PFD-blad
    tk = Tekening(delen["xl/drawings/drawing1.xml"])
    Y_A, Y_O = 584.0, 696.0                         # hoogte leiding A en leiding naar AK
    X_ITM, X_AK = 238.56, 207.32                    # rechterkant ITM-blok en luchtkoeler
    DX = 110.0                                      # E-201 schuift naar rechts voor XV-201
    for nr in (69, 70, 71):
        tk.verschuif(nr, DX)
    xe, ye, we, he = tk.positie(69)
    X_E = xe + we / 2                               # hart E-201
    X_E_L = xe + 1 - 26.27                          # pijlpunt vóór E-201 (zelfde afstand als origineel)
    VL, VB, VH = 380.0, 36.0, 30.0                  # driewegklep: linkerpunt, breedte, hoogte
    VX = VL + VB / 2
    for nr in (50, 52):                             # TW1/TW3 beginnen nu na de verschoven E-201
        x, y, w, h = tk.positie(nr)
        pad = tk.anker[nr].find(f".//{q(DA, 'path')}")
        pts = [(int(p.get("x")) / EMU + x, int(p.get("y")) / EMU + y) for p in pad.iter(q(DA, "pt"))]
        pts = [(px + DX if px < x + w / 2 else px, py) for px, py in pts]
        tk.lijn(pts, nr=nr)
    for nr in (51, 53):
        x, y, w, h = tk.positie(nr)
        tk.zet(nr, (535.34 + DX + 847.74) / 2 - w / 2, y)
    x, y, w, h = tk.positie(166)
    tk.zet(166, X_E + 4, y)                         # 'Teruggewonnen …' rechts van A2
    tk.anker[166].find(f".//{q(DA, 'pPr')}").set("algn", "l")

    tk.lijn([(X_ITM, Y_A), (VL - 1, Y_A)], nr=44)                       # A: ITM → XV-201
    tk.lijn([(X_E, 610.0), (X_E, Y_O), (VX + 6, Y_O)], nr=46)          # A2: E-201 → samenkomst
    nieuwe_lijnen = [
        tk.lijn([(VL + VB + 1, Y_A), (X_E_L, Y_A)], naam="Leiding A1"),             # XV-201 → E-201
        tk.lijn([(VX, Y_A + VH - 10 + 1), (VX, Y_O - 6)], naam="Leiding A0"),       # omloop
        tk.lijn([(VX - 6, Y_O), (X_AK, Y_O)], naam="Leiding A3"),                   # samenkomst → AK
    ]
    regels = lambda s: s.split("\n")
    w3, h3 = 116.0, 40.0
    tk.label((X_ITM + VL - 1) / 2 - w3 / 2, Y_A - 4 - h3, w3, h3, "PFD!$B$75", regels(labels[75][3]), nr=45)
    x, y, w, h = tk.positie(47)
    tk.zet(47, (VX + 6 + X_E) / 2 - w / 2, y)                                       # label A2
    nieuwe_labels = [
        tk.label((VL + VB + 1 + X_E_L) / 2 - w3 / 2, Y_A - 4 - h3, w3, h3, "PFD!$B$111", regels(labels[111][3]),
                 naam="A1"),
        tk.label(VX - 6 - w3, Y_A + 26, w3, h3, "PFD!$B$110", regels(labels[110][3]), naam="A0", uitlijning="r"),
        tk.label((X_AK + VX - 6) / 2 - w3 / 2, Y_O + 4, w3, h3, "PFD!$B$112", regels(labels[112][3]), naam="A3"),
    ]
    klep = tk.vorm(VL, Y_A - 10, VB, VH, [
        [(0, 0), (VB / 2, 10), (0, 20)], [(VB, 0), (VB / 2, 10), (VB, 20)], [(VB / 2, 10), (VB - 6, VH), (6, VH)],
    ], naam="XV-201")
    stip = tk.vorm(VX - 3.5, Y_O - 3.5, 7, 7, None, naam="Samenkomst A0/A2", vulling="383838", lijn="383838",
                   dikte=9525, prst="ellipse")
    titel = tk.tekstvak(VX - 30, Y_A - 31, 60, 20, "XV-201", tk.tekst_sjabloon, "XV-201")
    stand = tk.tekstvak(VX + 6, Y_A + 22, 180, 17, status, tk.sub_sjabloon, "XV-201", koppeling="PFD!$B$113",
                        uitlijning="l")
    tk.voeg_in_na(49, nieuwe_lijnen + nieuwe_labels)
    tk.voeg_in_na(74, [klep, stip, titel])
    tk.voeg_in_na(167, [stand])
    tk.anker[74].find(f".//{q(DA, 't')}").text = "Luchtkoeler · in elke unit"   # AK zit in elke ITM-unit
    beschrijving = tk.anker[41]
    beschrijving.find(f".//{q(DA, 't')}").text = ("ITM-koelcircuit (AK direct op de ITM, E-201 bij te schakelen via XV-201), "
                                                  "TW-water en de koudemiddelkring van WP-202.")
    tk._plaats(beschrijving, *tk.positie(41)[:2], 760.0, tk.positie(41)[3])

    # ---- werkmap: namen, volledige herberekening bij openen, rekenketen weg
    namen = {"E201_aan": "'E-201'!$C$15"}
    for veld, kol in (("T_C", "C"), ("p_barg", "D"), ("rho_kg_m3", "E"), ("m_kg_h", "F"), ("V_m3_h", "G")):
        namen[f"A_{veld}"] = f"ITM!${kol}$26"
        namen[f"A1_{veld}"] = f"'E-201'!${kol}$18"
        namen[f"A0_{veld}"] = f"'E-201'!${kol}$22"
        namen[f"A3_{veld}"] = f"AK!${kol}$14"
    wbx = etree.fromstring(delen["xl/workbook.xml"])
    dn = wbx.find(q(M, "definedNames"))
    bestaand = {d.get("name"): d for d in dn}
    for naam, ref in namen.items():
        if naam in bestaand:
            bestaand[naam].text = ref
        else:
            d = etree.SubElement(dn, q(M, "definedName"), name=naam)
            d.text = ref
    for d in sorted(dn, key=lambda d: d.get("name").lower()):
        dn.remove(d)
        dn.append(d)
    calc = wbx.find(q(M, "calcPr"))
    calc.set("fullCalcOnLoad", "1")
    delen["xl/workbook.xml"] = etree.tostring(wbx, xml_declaration=True, encoding="UTF-8", standalone=True)
    delen.pop("xl/calcChain.xml", None)
    delen["xl/_rels/workbook.xml.rels"] = re.sub(rb'<Relationship [^>]*calcChain[^>]*/>', b"",
                                                 delen["xl/_rels/workbook.xml.rels"])
    delen["[Content_Types].xml"] = re.sub(rb'<Override [^>]*calcChain[^>]*/>', b"", delen["[Content_Types].xml"])

    for naam, pad in bladen.items():
        delen[pad] = B[naam].xml()
    delen["xl/drawings/drawing1.xml"] = tk.xml()
    with zipfile.ZipFile(doel, "w", zipfile.ZIP_DEFLATED) as zuit:
        for info in zin.infolist():
            if info.filename in delen:
                zuit.writestr(info, delen[info.filename])
    print("geschreven:", doel)


if __name__ == "__main__":
    pas_aan(sys.argv[1], sys.argv[2])
