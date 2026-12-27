"""Google Fonts Latin Core (minimum Latin glyph set) for coverage checks.

Nice-names as published in googlefonts/glyphsets
(data/results/txt/nice-names/GF_Latin_Core.txt).  ".locl*" / ".alt" variants
share their base glyph's codepoint, and ".notdef" is structural.

Originally lived in tools/sfd_to_kicad.py (the one-time SFD -> KiCad
migration); extracted here because the verification scripts still need the
set long after the migration is done.
"""

# ----------------------------------------------------------------------------
# GF Latin Core (minimum Latin glyph set required by Google Fonts).
# ----------------------------------------------------------------------------
GF_LATIN_CORE = """
dollar percent ampersand plus less equal greater at asciicircum bar
asciitilde cent sterling yen section copyright registered degree paragraph
multiply divide euro trademark minus space nbspace .notdef
periodcentered.loclCAT periodcentered.loclCAT.case exclam quotedbl numbersign
quotesingle parenleft parenright asterisk comma hyphen period slash colon
semicolon question bracketleft backslash bracketright underscore braceleft
braceright exclamdown guillemetleft periodcentered guillemetright questiondown
endash emdash quoteleft quoteright quotesinglbase quotedblleft quotedblright
quotedblbase bullet ellipsis guilsinglleft guilsinglright zero one two three
four five six seven eight nine grave dieresis macron acute cedilla circumflex
caron breve dotaccent ring ogonek tilde hungarumlaut gravecomb acutecomb
circumflexcomb tildecomb macroncomb brevecomb dotaccentcomb dieresiscomb
ringcomb hungarumlautcomb caroncomb commaaccentcomb cedillacomb ogonekcomb
caroncomb.alt A B C D E F G H I J K L M N O P Q R S T U V W X Y Z a b c d e f g
h i j k l m n o p q r s t u v w x y z ordfeminine ordmasculine Agrave Aacute
Acircumflex Atilde Adieresis Aring AE Ccedilla Egrave Eacute Ecircumflex
Edieresis Igrave Iacute Icircumflex Idieresis Eth Ntilde Ograve Oacute
Ocircumflex Otilde Odieresis Oslash Ugrave Uacute Ucircumflex Udieresis
Yacute Thorn germandbls agrave aacute acircumflex atilde adieresis aring ae
ccedilla egrave eacute ecircumflex edieresis igrave iacute icircumflex
idieresis eth ntilde ograve oacute ocircumflex otilde odieresis oslash ugrave
uacute ucircumflex udieresis yacute thorn ydieresis Amacron amacron Abreve
abreve Aogonek aogonek Cacute cacute Cdotaccent cdotaccent Ccaron ccaron
Dcaron dcaron Dcroat dcroat Emacron emacron Edotaccent edotaccent Eogonek
eogonek Ecaron ecaron Gbreve gbreve Gdotaccent gdotaccent Gcommaaccent
gcommaaccent Hbar hbar Imacron imacron Iogonek iogonek Idotaccent idotless
Kcommaaccent kcommaaccent Lacute lacute Lcommaaccent lcommaaccent Lcaron
lcaron Lslash lslash Nacute nacute Ncommaaccent ncommaaccent Ncaron ncaron
Ohungarumlaut ohungarumlaut OE oe Racute racute Rcaron rcaron Sacute sacute
Scedilla scedilla Scaron scaron Tcaron tcaron Umacron umacron Uring uring
Uhungarumlaut uhungarumlaut Uogonek uogonek Wcircumflex wcircumflex Ycircumflex
ycircumflex Ydieresis Zacute zacute Zdotaccent zdotaccent Zcaron zcaron
Scommaaccent scommaaccent Tcommaaccent tcommaaccent jdotless Wgrave wgrave
Wacute wacute Wdieresis wdieresis Germandbls Ygrave ygrave idotaccent
""".split()

# Codepoints for GF names that fontTools' (older) AGL table does not know.
AGL_FALLBACK = {
    "nbspace": 0x00A0,
    "Germandbls": 0x1E9E,
    "idotless": 0x0131,
    "idotaccent": 0x0130,   # GF alias of Idotaccent (deduped by codepoint)
    "jdotless": 0x0237,
    "Scommaaccent": 0x0218,
    "scommaaccent": 0x0219,
    "Tcommaaccent": 0x021A,
    "tcommaaccent": 0x021B,
    "Gcommaaccent": 0x0122,
    "gcommaaccent": 0x0123,
    "Kcommaaccent": 0x0136,
    "kcommaaccent": 0x0137,
    "Lcommaaccent": 0x013A,
    "lcommaaccent": 0x013B,
    "Ncommaaccent": 0x0145,
    "ncommaaccent": 0x0146,
    "euro": 0x20AC,
    "guillemetleft": 0x00AB,   # AGL spells it 'guillemotleft'
    "guillemetright": 0x00BB,
    "circumflexcomb": 0x0302,
    "macroncomb": 0x0304,
    "brevecomb": 0x0306,
    "dotaccentcomb": 0x0307,
    "dieresiscomb": 0x0308,
    "ringcomb": 0x030A,
    "hungarumlautcomb": 0x030B,
    "caroncomb": 0x030C,
    "commaaccentcomb": 0x0326,
    "cedillacomb": 0x0327,
    "ogonekcomb": 0x0328,
}


def gf_latin_core_codepoints():
    """GF Latin Core nice-names -> {codepoint: nice-name} (first wins)."""
    from fontTools.agl import AGL2UV
    out, unresolved = {}, []
    for name in GF_LATIN_CORE:
        if name == ".notdef":
            continue
        base = name.split(".", 1)[0]
        cp = AGL2UV.get(base)
        if cp is None:
            cp = AGL_FALLBACK.get(base)
        if cp is None:
            unresolved.append(name)
            continue
        out.setdefault(cp, name)
    if unresolved:
        print(f"  ! GF names with no known codepoint: {unresolved}")
    return out