"""What a DJ reads from a request that names no genre: the occasion, the mood,
the era, the time of day, the weather and the crowd. Data, not if-statements:
every entry says which styles fit (best first), an energy range, a vocals
preference and an arc hint. infer() combines what a text matches; the
planner turns the styles into the library's playlists (style_playlists) and,
when a set runs short, tops up only from a style's NEIGHBOURS.

A genre named in the text always wins over this table (the planner only asks
it when no playlist was named). English and Dutch words side by side.

TODO after the merge with the rulebook branch: rulebook.STYLES / track_style
cover the mixing styles (house, techno, hard_techno, ...); this table keeps
the wider listening styles (jazz, classical, country, ...) and maps onto them.
"""

import re

# ── styles: how a playlist name tells its style ──────────────────────────
# Checked in order, the first match wins: specific before general ("Zware
# Techno House" is hard techno, "Disco funky jazzy groove house" is disco,
# "EDX house deep phonk" is deep house). A match is a set of words that must
# all be in the name.
STYLE_MATCH = (
    ("hard_techno", ({"zware", "techno"}, {"hard", "techno"}, {"hardtechno"}, {"schranz"}, {"shranz"},
                     {"industrial"}, {"hardgroove"})),
    ("hardcore", ({"gabber"}, {"hardcore"}, {"harcore"}, {"hardstyle"}, {"frenchcore"})),
    ("deep_house", ({"deep", "house"}, {"deephouse"})),
    ("lofi", ({"lofi"}, {"lo", "fi"})),
    ("disco", ({"disco"}, {"funky"}, {"funk"}, {"boogie"}, {"nu", "disco"})),
    ("techno", ({"techno"}, {"minimal"})),
    ("house", ({"house"}, {"garage"})),
    ("trance", ({"trance"}, {"euro"}, {"eurodance"})),
    ("dnb", ({"dnb"}, {"jungle"}, {"drum", "bass"})),
    ("hiphop", ({"hiphop"}, {"hip", "hop"}, {"rap"}, {"rnb"}, {"trap"}, {"grime"})),
    ("soul", ({"soul"}, {"motown"}, {"neo", "soul"})),
    ("jazz", ({"jazz"}, {"jazzy"}, {"swing"}, {"bebop"}, {"bossa"})),
    ("classical", ({"classical"}, {"klassiek"}, {"klassieke"}, {"orchestral"}, {"orkest"}, {"piano"},
                   {"opera"}, {"baroque"})),
    ("ambient", ({"ambient"}, {"meditation"}, {"sleep"}, {"slaap"})),
    ("downtempo", ({"downtempo"}, {"chillout"}, {"chill"}, {"lounge"}, {"trip", "hop"}, {"triphop"})),
    ("latin", ({"latin"}, {"latino"}, {"reggaeton"}, {"salsa"}, {"bachata"}, {"cumbia"}, {"urbano"})),
    ("reggae", ({"reggae"}, {"dancehall"}, {"dub"}, {"ska"})),
    ("afro", ({"afro"}, {"afrobeat"}, {"afrobeats"}, {"amapiano"})),
    ("country", ({"country"}, {"bluegrass"}, {"americana"})),
    ("acoustic", ({"acoustic"}, {"akoestisch"}, {"folk"}, {"singer", "songwriter"})),
    ("metal", ({"metal"},)),
    ("rock", ({"rock"}, {"punk"}, {"indie"}, {"stoner"}, {"grunge"}, {"alternative"})),
    ("pop", ({"pop"}, {"commercieel"}, {"charts"}, {"top40"}, {"hits"}, {"nederpop"}, {"schlager"})),
)
STYLES = tuple(s for s, _ in STYLE_MATCH)

# The closest styles, best first: where a set may top up when the asked ones run
# out (never further: a shorter set beats wrong music).
NEIGHBOURS = {
    "techno": ("hard_techno", "house", "trance"),
    "hard_techno": ("techno", "hardcore"),
    "hardcore": ("hard_techno",),
    "house": ("deep_house", "disco", "techno"),
    "deep_house": ("house", "downtempo", "disco"),
    "disco": ("house", "soul", "deep_house"),
    "trance": ("techno", "house"),
    "dnb": ("hard_techno",),
    "hiphop": ("soul", "lofi", "afro"),
    "soul": ("disco", "jazz", "hiphop"),
    "jazz": ("soul", "disco", "lofi", "downtempo"),
    "classical": ("ambient", "downtempo", "acoustic"),
    "ambient": ("downtempo", "classical", "lofi"),
    "downtempo": ("lofi", "ambient", "deep_house", "jazz"),
    "lofi": ("downtempo", "jazz", "hiphop"),
    "latin": ("afro", "reggae", "pop"),
    "reggae": ("afro", "latin", "hiphop"),
    "afro": ("latin", "house", "reggae"),
    "country": ("acoustic", "rock", "pop"),
    "acoustic": ("country", "pop", "soul"),
    "metal": ("rock",),
    "rock": ("metal", "pop", "country"),
    "pop": ("disco", "rock", "hiphop"),
}

_WORD = re.compile(r"[a-z0-9]+")


def _norm(text):
    return (str(text or "").lower().replace("hip-hop", "hiphop").replace("hip hop", "hiphop")
            .replace("lo-fi", "lofi").replace("r&b", "rnb").replace("drum and bass", "dnb")
            .replace("drum & bass", "dnb").replace("d&b", "dnb"))


def playlist_styles(name):
    """Every style a playlist name says, its own (first) style first: "lo-fi
    hip-hop downtempo and chillout" is lofi, and downtempo and hiphop too."""
    seq = _WORD.findall(_norm(name))
    words = set(seq)
    found = []
    for order, (style, needs) in enumerate(STYLE_MATCH):
        hits = [need for need in needs if need <= words]
        if hits:
            # where the name says it: the first word of a name is its main style
            # ("Rock punk metal" is rock, "Disco funky jazzy groove house" disco)
            at = min(min(seq.index(w) for w in need) for need in hits)
            found.append((at, order, style))
    return [style for _, _, style in sorted(found)]


def playlist_style(name):
    """The style of a playlist name (STYLE_MATCH), None when nothing matches."""
    styles = playlist_styles(name)
    return styles[0] if styles else None


def style_playlists(style, playlists):
    """The playlists of one style; without any, the ones that also say it ("jazzy"
    in a disco house playlist is the closest the library has to jazz)."""
    own = [p for p in playlists if playlist_style(p) == style]
    return own or [p for p in playlists if style in playlist_styles(p)]


def neighbours(styles):
    """The closest styles of `styles` (not the styles themselves), best first."""
    out = []
    for s in styles:
        for n in NEIGHBOURS.get(s, ()):
            if n not in styles and n not in out:
                out.append(n)
    return out


# ── the table ─────────────────────────────────────────────────────────────
# (kind, words, styles best first, (energy low, high), vocals, arc)
# arc: warm-up (opening, no peak), steady, peak (an arc with a peak), wind-down
# (calmer towards the end), rise (keeps building). vocals: any / less / more.
# A word is a whole word or a phrase ("sunday morning", "zondagochtend").
O, M, E, T, A = "occasion", "mood", "era", "time", "audience"
TABLE = (
    # occasions
    (O, ("bbq", "barbecue", "barbeque", "grill", "braai", "barbecuen"),
     ("disco", "house", "hiphop", "pop", "soul"), (0.35, 0.7), "any", "peak"),
    (O, ("garden party", "tuinfeest", "garden", "tuin", "picnic", "picknick"),
     ("disco", "house", "pop", "soul"), (0.3, 0.65), "any", "peak"),
    (O, ("house party", "huisfeest", "home party"), ("house", "disco", "hiphop", "pop"), (0.45, 0.85), "any", "peak"),
    (O, ("pre party", "preparty", "pre-party", "pre drinks", "predrinks", "indrinken", "voorfeest", "borrel vooraf"),
     ("house", "disco", "hiphop"), (0.4, 0.75), "any", "rise"),
    (O, ("after party", "afterparty", "after-party", "afters", "nafeest"),
     ("techno", "deep_house", "house"), (0.5, 0.8), "less", "wind-down"),
    (O, ("birthday", "verjaardag", "jarig", "bday"), ("pop", "disco", "house", "hiphop"), (0.4, 0.8), "more", "peak"),
    (O, ("wedding", "bruiloft", "trouwfeest", "huwelijk"), ("pop", "disco", "soul", "house"), (0.35, 0.85), "more", "peak"),
    (O, ("ceremony", "ceremonie", "first dance", "openingsdans", "eerste dans"),
     ("classical", "acoustic", "soul", "pop"), (0.1, 0.35), "any", "steady"),
    (O, ("dinner", "diner", "etentje", "dinner party", "supper", "avondeten"),
     ("jazz", "soul", "deep_house", "downtempo"), (0.15, 0.4), "less", "steady"),
    (O, ("date night", "date", "romantic dinner", "afspraakje"), ("soul", "jazz", "downtempo", "deep_house"),
     (0.15, 0.4), "any", "steady"),
    (O, ("brunch", "ontbijt", "breakfast", "koffie", "coffee"), ("jazz", "soul", "acoustic", "lofi"),
     (0.15, 0.4), "any", "steady"),
    (O, ("sunday morning", "zondagochtend", "lazy sunday", "luie zondag"), ("jazz", "soul", "acoustic", "lofi"),
     (0.1, 0.35), "any", "steady"),
    (O, ("cleaning", "schoonmaken", "poetsen", "opruimen", "chores", "huishouden"),
     ("pop", "disco", "house", "rock"), (0.5, 0.8), "more", "steady"),
    (O, ("cooking", "koken", "kitchen", "keuken"), ("soul", "disco", "jazz", "latin"), (0.3, 0.6), "any", "steady"),
    (O, ("coding", "code", "programming", "programmeren", "focus", "study", "studeren", "studying", "work", "werk",
         "werken", "concentration", "concentratie", "deep work"),
     ("deep_house", "lofi", "downtempo", "techno"), (0.25, 0.55), "less", "steady"),
    (O, ("reading", "lezen", "book", "boek"), ("classical", "jazz", "ambient", "lofi"), (0.05, 0.25), "less", "steady"),
    (O, ("workout", "gym", "training", "sport", "sporten", "fitness", "crossfit", "lifting"),
     ("house", "hiphop", "techno", "dnb"), (0.7, 0.95), "any", "rise"),
    (O, ("running", "hardlopen", "jogging", "run", "rennen"), ("dnb", "house", "techno", "pop"), (0.7, 0.95), "any", "steady"),
    (O, ("cycling", "fietsen", "spinning", "bike"), ("techno", "house", "trance", "dnb"), (0.65, 0.95), "any", "rise"),
    (O, ("yoga", "stretching", "meditation", "mediteren", "pilates"), ("ambient", "downtempo", "classical"),
     (0.0, 0.25), "less", "steady"),
    (O, ("sauna", "spa", "wellness", "massage"), ("ambient", "downtempo", "classical"), (0.0, 0.2), "less", "steady"),
    (O, ("road trip", "roadtrip", "autorit", "car ride", "on the road", "onderweg", "drive", "driving"),
     ("rock", "pop", "country", "disco"), (0.45, 0.75), "more", "steady"),
    (O, ("commute", "woon werk", "forenzen", "train ride", "treinreis"), ("pop", "lofi", "hiphop", "deep_house"),
     (0.3, 0.6), "any", "steady"),
    (O, ("beach", "strand", "beach party", "strandfeest", "beach bar", "strandtent"),
     ("deep_house", "latin", "reggae", "house"), (0.35, 0.7), "any", "peak"),
    (O, ("pool party", "poolparty", "zwembad"), ("house", "latin", "hiphop", "pop"), (0.5, 0.85), "any", "peak"),
    (O, ("festival warm up", "festival warmup", "festival", "festivalwarmup"), ("house", "techno", "trance"),
     (0.5, 0.85), "any", "rise"),
    (O, ("club night", "club", "clubnacht", "night out", "stappen", "uitgaan"), ("house", "techno"), (0.55, 0.95),
     "any", "peak"),
    (O, ("warehouse", "rave", "loods", "illegal", "underground rave", "free party"), ("techno", "hard_techno"),
     (0.65, 1.0), "less", "peak"),
    (O, ("boat party", "boot", "bootfeest", "boat", "rondvaart"), ("house", "disco", "pop"), (0.45, 0.8), "any", "peak"),
    (O, ("christmas", "kerst", "kerstmis", "xmas", "kerstdiner"), ("soul", "pop", "jazz", "classical"),
     (0.2, 0.6), "more", "steady"),
    (O, ("new year", "new years eve", "nye", "oud en nieuw", "oudejaarsavond", "oudjaar", "silvester"),
     ("pop", "house", "disco", "hiphop"), (0.5, 0.95), "more", "peak"),
    (O, ("halloween",), ("techno", "rock", "pop"), (0.4, 0.8), "any", "peak"),
    (O, ("kids party", "kinderfeest", "kids", "children", "kinderen", "kinderfeestje"), ("pop", "disco"),
     (0.4, 0.75), "more", "steady"),
    (O, ("office party", "bedrijfsfeest", "personeelsfeest", "office", "kantoor", "vrijdagmiddagborrel"),
     ("pop", "disco", "house"), (0.35, 0.75), "more", "peak"),
    (O, ("lounge", "bar", "cocktail", "cocktails", "background", "achtergrond", "borrel", "drinks", "apero", "aperitief"),
     ("deep_house", "downtempo", "jazz", "soul"), (0.2, 0.45), "less", "steady"),
    (O, ("shop", "winkel", "store", "boutique", "retail"), ("deep_house", "pop", "downtempo"), (0.25, 0.5), "any", "steady"),
    (O, ("wake up", "wakker worden", "waking up", "opstaan", "alarm"), ("acoustic", "soul", "pop", "jazz"),
     (0.15, 0.5), "any", "rise"),
    (O, ("sleep", "slapen", "bedtime", "slaap", "falling asleep", "inslapen"), ("ambient", "classical", "downtempo"),
     (0.0, 0.15), "less", "wind-down"),
    (O, ("karaoke", "sing along", "meezingen", "meezinger", "meezingers"), ("pop", "rock", "disco"), (0.45, 0.8), "more", "peak"),
    (O, ("carnival", "carnaval", "kermis"), ("pop", "latin", "hardcore"), (0.6, 0.95), "more", "peak"),
    (O, ("gaming", "game night", "gamen"), ("dnb", "techno", "trance", "hiphop"), (0.5, 0.85), "less", "steady"),
    # moods
    (M, ("happy", "blij", "vrolijk", "feel good", "feelgood", "good vibes", "fun", "leuk", "gezellig", "zonnig"),
     ("disco", "pop", "house", "soul"), (0.45, 0.8), "more", None),
    (M, ("sad", "verdrietig", "heartbreak", "liefdesverdriet", "crying"), ("acoustic", "soul", "downtempo", "classical"),
     (0.1, 0.35), "any", None),
    (M, ("melancholic", "melancholy", "melancholisch", "weemoedig", "moody"), ("downtempo", "deep_house", "techno",
                                                                           "ambient"), (0.2, 0.55), "less", None),
    (M, ("romantic", "romantisch", "love", "liefde", "sensual"), ("soul", "jazz", "acoustic", "downtempo"),
     (0.15, 0.4), "any", None),
    (M, ("angry", "boos", "rage", "woedend", "aggressive", "agressief"), ("metal", "rock", "hard_techno", "hardcore"),
     (0.75, 1.0), "any", None),
    (M, ("energetic", "energiek", "uptempo", "pumping", "power", "hyped", "lit"), ("house", "techno", "dnb", "pop"),
     (0.7, 0.95), "any", None),
    (M, ("chill", "chilled", "relaxed", "relax", "ontspannen", "rustig", "mellow", "laid back", "easy"),
     ("downtempo", "deep_house", "lofi", "soul"), (0.15, 0.45), "any", None),
    (M, ("dreamy", "dromerig", "floaty", "ethereal"), ("ambient", "downtempo", "trance", "deep_house"),
     (0.15, 0.5), "less", None),
    (M, ("dark", "donker", "duister", "gloomy"), ("techno", "hard_techno", "dnb"), (0.5, 0.9), "less", None),
    (M, ("uplifting", "euphoric", "euforisch", "positive", "positief"), ("trance", "house", "disco"), (0.6, 0.9), "any", None),
    (M, ("nostalgic", "nostalgisch", "memories", "herinneringen"), ("pop", "disco", "rock", "soul"), (0.35, 0.7), "more", None),
    (M, ("funky", "funk"), ("disco", "soul", "house"), (0.45, 0.75), "any", None),
    (M, ("groovy", "groove", "grooving"), ("disco", "house", "deep_house", "soul"), (0.45, 0.75), "any", None),
    (M, ("epic", "episch", "cinematic", "filmisch", "orchestral"), ("classical", "trance"), (0.4, 0.9), "less", None),
    (M, ("trippy", "psychedelic", "psychedelisch", "psy", "hypnotic", "hypnotisch"), ("techno", "trance", "downtempo"),
     (0.5, 0.85), "less", None),
    (M, ("sexy", "sensueel", "steamy", "seductive"), ("soul", "deep_house", "hiphop", "latin"), (0.3, 0.6), "any", None),
    (M, ("peaceful", "vredig", "calm", "kalm", "serene", "quiet", "stil"), ("ambient", "classical", "acoustic"),
     (0.0, 0.25), "less", None),
    (M, ("party", "feest", "feestje", "dance", "dansen", "dancing"), ("house", "pop", "disco", "hiphop"),
     (0.55, 0.9), "any", None),
    # eras and vibes
    (E, ("70s", "seventies", "jaren 70", "jaren zeventig"), ("disco", "soul", "rock"), (0.4, 0.75), "more", None),
    (E, ("80s", "eighties", "jaren 80", "jaren tachtig"), ("pop", "disco", "rock"), (0.45, 0.8), "more", None),
    (E, ("90s", "nineties", "jaren 90", "jaren negentig"), ("trance", "hiphop", "pop", "house"), (0.5, 0.85), "more", None),
    (E, ("2000s", "noughties", "jaren 00", "jaren nul"), ("pop", "hiphop", "house"), (0.5, 0.85), "more", None),
    (E, ("old school", "oldschool", "ouderwets"), ("hiphop", "house", "disco"), (0.45, 0.8), "any", None),
    (E, ("throwback", "throwbacks", "retro", "oldies", "golden oldies"), ("pop", "disco", "soul", "rock"),
     (0.4, 0.75), "more", None),
    (E, ("classics", "klassiekers", "evergreens", "all time"), ("pop", "disco", "rock", "soul"), (0.4, 0.8), "more", None),
    (E, ("underground",), ("techno", "deep_house", "house"), (0.5, 0.85), "less", None),
    (E, ("commercial", "commercieel", "charts", "top 40", "top40", "hits", "mainstream"), ("pop", "hiphop", "house"),
     (0.5, 0.85), "more", None),
    # time of day and weather
    (T, ("morning", "ochtend", "early"), ("acoustic", "jazz", "soul", "lofi"), (0.15, 0.45), "any", "rise"),
    (T, ("afternoon", "middag", "midday"), ("disco", "house", "pop", "soul"), (0.35, 0.65), "any", None),
    (T, ("evening", "avond"), ("deep_house", "soul", "house"), (0.35, 0.7), "any", None),
    (T, ("late night", "laat", "midnight", "middernacht", "night", "nacht", "after hours", "afterhours"),
     ("techno", "deep_house", "house"), (0.45, 0.85), "less", None),
    (T, ("sunset", "zonsondergang", "golden hour"), ("deep_house", "downtempo", "house"), (0.3, 0.6), "less", "wind-down"),
    (T, ("sunrise", "zonsopgang", "dawn", "daybreak"), ("deep_house", "trance", "ambient"), (0.3, 0.65), "less", "rise"),
    (T, ("rainy", "rain", "regen", "regenachtig", "grey", "grijs", "storm"), ("lofi", "downtempo", "jazz", "acoustic"),
     (0.15, 0.4), "any", None),
    (T, ("sunny", "sun", "zon", "summer", "zomer", "hot"), ("disco", "house", "latin", "reggae"),
     (0.45, 0.8), "any", None),
    (T, ("winter", "cold", "koud", "snow", "sneeuw", "cosy", "cozy", "knus"), ("jazz", "soul", "acoustic", "downtempo"),
     (0.15, 0.45), "any", None),
    (T, ("autumn", "herfst"), ("jazz", "acoustic", "lofi", "downtempo"), (0.2, 0.45), "any", None),
    (T, ("spring", "lente", "voorjaar"), ("disco", "pop", "acoustic", "house"), (0.35, 0.7), "any", None),
    # audience
    (A, ("friends", "vrienden", "mates", "maten", "crew"), ("house", "disco", "hiphop", "pop"), (0.4, 0.8), "any", None),
    (A, ("family", "familie", "parents", "ouders", "grandparents", "opa", "oma"), ("pop", "disco", "soul"),
     (0.3, 0.65), "more", None),
    (A, ("older crowd", "older people", "ouderen", "50 plus", "50+"), ("soul", "disco", "pop", "rock"),
     (0.3, 0.65), "more", None),
    (A, ("mixed crowd", "gemengd publiek", "everyone", "iedereen", "all ages"), ("pop", "disco", "house"),
     (0.4, 0.75), "more", None),
    (A, ("colleagues", "collega", "collegas", "team"), ("pop", "disco", "house"), (0.35, 0.7), "more", None),
)
# "a bit of everything": no genre limit at all (the set is still a mixable path)
MIXED_WORDS = ("mixed", "mixed genre", "mixed genres", "variety", "everything", "all genres", "any genre", "eclectic",
               "gemengd", "van alles", "alles", "allerlei", "mix van alles")

# how much each kind counts when several match (the occasion leads)
KIND_WEIGHT = {O: 1.0, M: 0.8, E: 0.7, T: 0.5, A: 0.4}


def _matches(text, word):
    return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text) is not None


def infer(text):
    """What the table reads from `text`: {"styles": best first, "energy": (lo, hi),
    "vocals", "arc", "matched": [(kind, word)]}; None when nothing matches.
    Styles are scored over every match (earlier in an entry scores more, an
    occasion counts most); energy is the weighted mean of the ranges; the arc
    and vocals come from the strongest match that gives one."""
    low = _norm(text)
    hits = []
    for kind, words, styles, energy, vocals, arc in TABLE:
        word = next((w for w in sorted(words, key=len, reverse=True) if _matches(low, w)), None)
        if word:
            hits.append((KIND_WEIGHT[kind], kind, word, styles, energy, vocals, arc))
    # a phrase hit ("sunday morning") swallows the single words inside it ("morning")
    hits = [h for h in hits if not any(h[2] != o[2] and " " in o[2] and _matches(o[2], h[2]) for o in hits)]
    if not hits:
        return None
    score = {}
    for weight, _, _, styles, _, _, _ in hits:
        for rank, style in enumerate(styles):
            score[style] = score.get(style, 0.0) + weight * (1.0 - 0.2 * rank)
    order = sorted(score, key=lambda s: (-score[s], STYLES.index(s)))
    total = sum(h[0] for h in hits)
    lo = sum(h[0] * h[4][0] for h in hits) / total
    hi = sum(h[0] * h[4][1] for h in hits) / total
    strongest = sorted(hits, key=lambda h: -h[0])
    arc = next((h[6] for h in strongest if h[6]), None)
    vocals = next((h[5] for h in strongest if h[5] != "any"), "any")
    return {"styles": order, "energy": (round(lo, 2), round(hi, 2)), "vocals": vocals, "arc": arc,
            "matched": [(h[1], h[2]) for h in hits]}


def says_mixed(text):
    """True when the text asks for a bit of everything."""
    low = _norm(text)
    return any(_matches(low, w) for w in MIXED_WORDS)


def styles_in_library(styles, playlists, main=2, extra=2):
    """(main playlists, also playlists): the first `main` styles of `styles` the
    library has, then the next `extra`. A style the library lacks is skipped;
    one or two main styles keep a set coherent."""
    found = [(s, style_playlists(s, playlists)) for s in styles]
    found = [(s, p) for s, p in found if p]
    first = [p for _, ps in found[:main] for p in ps]
    rest = [p for _, ps in found[main:main + extra] for p in ps]
    return first, rest


def guidance(limit=None):
    """Short lines for an LLM prompt, made from the table, so the LLM reads an
    occasion the same way as the keyword reader."""
    lines = []
    for kind, words, styles, energy, vocals, arc in TABLE[:limit]:
        if kind not in (O, M):
            continue
        lines.append(f"- {words[0]}: {', '.join(styles[:3])}; energy {energy[0]:.1f}-{energy[1]:.1f}"
                     + (f"; {arc}" if arc else ""))
    return lines


def neighbour_lines():
    """Style neighbours as prompt lines."""
    return [f"- {s}: {', '.join(n)}" for s, n in NEIGHBOURS.items()]
