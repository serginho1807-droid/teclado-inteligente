"""Motor del teclado: diccionario, sugerencias, corrección y aprendizaje.
No depende de Windows, así se puede probar solo (pruebas.py)."""
import bisect
import functools
import heapq
import json
import math
import os
import re
import unicodedata

import wordfreq

# Frecuencias reales del español (wordfreq), en apariciones por cada mil millones
COMUN = 30000      # palabra corriente (≈ zipf 4.5)
RARA = 300         # palabra muy poco usada (≈ zipf 2.5)
FREC_PONER = 3000  # el espacio solo completa con palabras al menos así de usadas (o tuyas)
FREC_CORREGIR = 1000  # y solo corrige a palabras al menos así ("etarras", "kétchup" no)
# palabritas que se escriben pegadas a la siguiente: "aveces", "porfavor", "aque"
UNIDAS = {"a", "de", "en", "por", "con", "sin", "para", "que", "lo", "la", "el", "se", "me",
          "te", "le", "al", "del", "un", "una", "no", "ya", "y", "o", "mi", "tu", "su", "es"}
COUN_ERRATA = 100000   # por debajo de esto, si Windows no la conoce, es una errata

TILDES = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú",
          "á": "á", "é": "é", "í": "í", "ó": "ó", "ú": "ú"}

# determinantes: si van con una "s" de más delante de algo singular, es un error
DET_SINGULAR = {"ese", "esa", "este", "esta", "aquel", "aquella", "un", "una", "el", "la",
                "mi", "tu", "su", "nuestro", "nuestra", "vuestro", "vuestra", "otro",
                "otra", "cada", "cualquier", "ningun", "ningún", "algun", "algún", "del", "al"}
# los plurales de verdad no se tocan ("las casa" puede ser "las casas")
DET_PLURAL = {"los", "las", "unos", "unas", "esos", "esas", "estos", "estas", "mis", "tus",
              "sus", "otros", "otras", "aquellos", "aquellas", "nuestros", "nuestras",
              "vuestros", "vuestras", "eso", "esto", "es", "tus", "dels"}

# palabras de 1-2 letras de verdad: con ellas el espacio nunca completa
CORTAS_REALES = {"a", "e", "o", "u", "y", "de", "el", "la", "lo", "le", "en", "es", "mi", "tu",
                 "te", "se", "si", "sí", "no", "ni", "ya", "yo", "un", "me", "ha", "he", "va",
                 "ve", "da", "di", "dé", "fe", "al", "ok", "oh", "ah", "eh", "ay", "uy", "ti",
                 "tú", "mí", "él", "sé", "té", "ir", "id", "ve", "vi", "vio", "pa", "q", "x"}
# tras estas palabras lo que viene suele ir en plural: "los mue" -> muebles
PIDE_PLURAL = {"los", "las", "unos", "unas", "esos", "esas", "estos", "estas", "mis", "tus",
               "sus", "otros", "otras", "aquellos", "aquellas", "nuestros", "nuestras",
               "vuestros", "vuestras", "dos", "tres", "cuatro", "cinco", "seis", "siete",
               "ocho", "nueve", "diez", "muchos", "muchas", "varios", "varias", "algunos",
               "algunas", "pocos", "pocas", "ciertos", "ciertas", "tantos", "tantas",
               "cuantos", "cuantas", "cuántos", "cuántas", "ambos", "ambas", "demás",
               "todos", "todas", "nuevos", "nuevas", "dichos", "dichas"}

# verbos tras los que qué/cómo/dónde/cuándo forman una pregunta indirecta
VERBOS_PREGUNTA = {
    "sé", "no se", "no sé", "sabes", "sabe", "sabemos", "saben", "saber", "sabía", "sabia",
    "sabías", "sabias", "sabrás", "dime", "dinos", "dígame", "digame", "decime", "dile",
    "diles", "pregunta", "pregunto", "pregunté", "pregunte", "preguntar", "preguntarle",
    "preguntale", "pregúntale", "averiguar", "averigua", "decidir", "decide", "decidimos",
    "imagina", "imagínate", "imaginate", "explica", "explícame", "explicame", "explicar",
    "entiendo", "entiendes", "entender", "depende de", "idea de", "cuéntame", "cuentame",
    "contar", "recuerdas", "recuerdo", "olvidé", "olvide", "elegir", "pensar", "veremos",
    "vemos", "mira", "miren", "fíjate", "fijate", "importa", "veré", "vere"}
ESTADOS = {"bien", "mal", "aquí", "aqui", "ahí", "ahi", "allí", "alli", "listo", "lista",
           "listos", "listas", "seguro", "segura", "loco", "loca", "cansado", "cansada",
           "enfermo", "enferma", "ocupado", "ocupada", "feliz", "contento", "contenta",
           "triste", "libre", "solo", "sola", "despierto", "despierta", "en", "de", "muy",
           "tan", "como", "cómo", "todavía", "aún", "aun", "ya"}
VERBOS_TU = {"eres", "tienes", "sabes", "puedes", "quieres", "vas", "haces", "dices",
             "crees", "piensas", "estabas", "tenías", "tenias", "fuiste", "dijiste",
             "sabías", "sabias", "también", "tambien", "mismo", "misma"}
AUN_SIN_TILDE = {"así", "asi", "cuando", "si", "sin", "con", "siendo", "sabiendo",
                 "teniendo", "a", "haciendo", "estando"}
CLITICOS = {"te", "le", "les", "me", "nos", "os"}
VERBOS_OPINION = {"parece", "parecen", "parecería", "pareció", "parecio", "pasa", "pasó",
                  "paso", "gusta", "gustó", "gusto", "gustaría", "gustaria", "apetece",
                  "ocurre", "ocurrió", "dijo", "dijeron", "dices", "opinas", "pareces",
                  "importa", "preocupa", "falta", "duele"}

# detrás de estas no hay "una cosa" (verbos y palabritas): no aplicar la concordancia
NO_SUSTANTIVO = {"son", "eran", "fueron", "serán", "seran", "sean", "están", "estan", "estaban",
                 "van", "iban", "tienen", "tenían", "hay", "han", "habían", "pueden", "que",
                 "de", "del", "con", "por", "para", "sin", "sobre", "entre", "y", "o", "pero",
                 "no", "ni", "se", "me", "te", "le", "les", "lo", "nos", "muy", "más", "mas",
                 "también", "tambien", "ya", "aquí", "aqui", "allí", "alli", "ahí", "ahi",
                 "bien", "mal", "cuando", "como", "donde", "porque", "aunque", "si", "sí"}

# palabras que llevan tilde cuando preguntan o exclaman
INTERROGATIVOS = {"que": "qué", "como": "cómo", "donde": "dónde", "adonde": "adónde",
                  "cuando": "cuándo", "cuanto": "cuánto", "cuanta": "cuánta",
                  "cuantos": "cuántos", "cuantas": "cuántas", "quien": "quién",
                  "quienes": "quiénes", "cual": "cuál", "cuales": "cuáles"}
ACENTUADOS = set(INTERROGATIVOS.values())
# lo que puede ir delante de la pregunta: "bueno pero entonces ¿cuándo...?"
ENTRADA_PREGUNTA = {"bueno", "pero", "entonces", "oye", "oiga", "mira", "pues", "ok",
                    "okey", "vale", "hola", "ah", "ay", "ya", "bien", "listo", "dale",
                    "perfecto", "claro", "igual", "sea", "osea", "y", "e", "o", "u", "ni",
                    "aja", "ajá", "eh", "uy", "jaja", "jajaja", "bueeeno", "amor", "oigan"}
PREPOSICIONES_PREGUNTA = {"a", "de", "en", "con", "para", "por", "desde", "hasta",
                          "hacia", "sobre", "sin", "entre", "según"}
# verbo que suele ir detrás y también lleva tilde: "cómo estás"
VERBO_TILDE = {"estas": "estás", "esta": "está", "estan": "están", "estais": "estáis"}
# siempre son pregunta, estén donde estén
PAREJAS_SIEMPRE = {("que", "tal"), ("como", "estas"), ("como", "estás"), ("donde", "estas"),
                   ("donde", "estás"), ("cuanto", "cuesta"), ("cuanto", "vale"),
                   ("cuanto", "cuestan"), ("cuanto", "valen")}
# son pregunta cuando empiezan la frase ("Que haces" sí; "lo que haces" no)
PAREJAS_INICIO = {("que", "haces"), ("que", "hora"), ("que", "hiciste"), ("que", "opinas"),
                  ("que", "piensas"), ("que", "quieres"), ("que", "necesitas"),
                  ("que", "dices"), ("que", "hay"), ("que", "pena"), ("que", "bien"),
                  ("que", "bueno"), ("que", "lindo"), ("que", "rico"), ("que", "horror"),
                  ("que", "susto"), ("que", "alegria"), ("que", "alegría"),
                  ("como", "vas"), ("como", "va"), ("como", "van"), ("como", "esta"),
                  ("como", "está"), ("como", "así"), ("como", "asi"), ("como", "sigues"),
                  ("como", "amaneciste"), ("como", "estuvo"),
                  ("donde", "esta"), ("donde", "está"), ("donde", "vives"),
                  ("donde", "queda"), ("cuando", "vienes"), ("cuando", "llegas"),
                  ("cuando", "puedes"), ("quien", "es"), ("quien", "eres"), ("cual", "es"), ("cuanto", "es"),
                  ("cuanto", "tiempo"), ("cuantos", "años")}

# letras que están justo debajo de cada número en el teclado
DIGITO_CERCA = {"1": "qa", "2": "wqs", "3": "ewd", "4": "rea", "5": "tr", "6": "yt",
                "7": "uy", "8": "iu", "9": "oi", "0": "op"}

PALABRA_RE =re.compile(r"[^\W\d_]+", re.UNICODE)


# Teclas vecinas (teclado español): "lod" -> "los" (la d está junto a la s)
_FILAS = ("qwertyuiop", "asdfghjklñ", "zxcvbnm")
# palabritas que suelen quedar pegadas a la siguiente ("quelos" = "que los")
FUNCIONALES = {"que", "de", "la", "las", "lo", "los", "el", "en", "se", "con", "por",
               "para", "un", "una", "al", "del", "les", "nos", "sin", "muy", "pero"}
VECINAS = {}
for _f, _fila in enumerate(_FILAS):
    for _i, _c in enumerate(_fila):
        VECINAS[_c] = set(_fila[max(0, _i - 1):_i + 2]) - {_c}
        for _otra, _d in ((_f - 1, (0, 1)), (_f + 1, (-1, 0))):
            if 0 <= _otra < 3:
                VECINAS[_c] |= {_FILAS[_otra][_i + k] for k in _d
                                if 0 <= _i + k < len(_FILAS[_otra])}
MUY_COMUN = 1000000        # "para", "los", "por", "como"...

# Esdrújulas que sin tilde también existen, pero como verbo: "número/numero",
# "página/pagina", "público/publico". Detrás de preposición o determinante
# no puede ir ese verbo, así que llevan tilde.
ESDRUJULA_RE = re.compile(r"[áéíóú][^aeiouáéíóú]+[aeiou]+[^aeiouáéíóú]+[aeiou]+[ns]?$")
PREP_TILDE = {"a", "de", "en", "con", "por", "sin", "desde", "hasta", "sobre", "para", "entre"}
DET_MASC = {"el", "un", "este", "ese", "aquel", "del", "al", "otro", "algún", "ningún", "mucho",
            "unos", "estos", "esos", "otros", "muchos", "primer", "nuevo", "mismo", "nuestro"}
DET_FEM = {"una", "esta", "esa", "aquella", "otra", "alguna", "ninguna", "mucha", "unas",
           "estas", "esas", "otras", "muchas", "nueva", "misma", "nuestra"}
DET_AMBOS = {"mi", "su", "mis", "tus", "sus", "cada"}
ARTICULOS_O_PRONOMBRE = {"la", "los", "las", "lo"}     # "la practica": puede ser verbo
VERBO_RARO = {"página", "páginas", "número", "números", "máquina", "máquinas", "último",
              "última", "últimos", "últimas", "artículo", "artículos", "lámpara", "lámparas",
              "título", "títulos", "médico", "médicos", "gráfica", "gráficas"}
# Verbo con pronombre pegado: "descargalos" -> "descárgalos"
ENCLITICO_RE = re.compile(r"[a-zñ]{3,}(?:me|te|se|lo|la|los|las|le|les|nos)$")

_DATOS = {}


def _cargar_datos(modulo, variable):
    """Los diccionarios (emojis, inglés, nombres) están en archivos .py al lado
    de este (también cuando llegan con una actualización automática)."""
    if modulo not in _DATOS:
        try:
            _DATOS[modulo] = getattr(__import__(modulo), variable)
        except ImportError:
            import importlib.util
            ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), modulo + ".py")
            try:
                spec = importlib.util.spec_from_file_location(modulo, ruta)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _DATOS[modulo] = getattr(mod, variable)
            except Exception:
                _DATOS[modulo] = {}
    return _DATOS[modulo]


def _cargar_emojis():
    return _cargar_datos("emojis_datos", "EMOJIS")


@functools.lru_cache(maxsize=300000)
def sin_tildes(s):
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


def distancia(a, b):
    """Número de letras cambiadas, puestas o quitadas entre a y b."""
    fila = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        nueva = [i]
        for j, cb in enumerate(b, 1):
            nueva.append(min(fila[j] + 1, nueva[j - 1] + 1, fila[j - 1] + (ca != cb)))
        fila = nueva
    return fila[-1]


def osa(a, b):
    """Distancia contando dos letras al revés como un solo error."""
    d = [[i + j if i * j == 0 else 0 for j in range(len(b) + 1)] for i in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def aplicar_mayus(original, sugerida):
    """Copia el uso de mayúsculas de lo que escribió el usuario."""
    if not original:
        return sugerida
    if len(original) > 1 and original.isupper():
        return sugerida.upper()
    if original[0].isupper():
        return sugerida[:1].upper() + sugerida[1:]
    return sugerida


class Motor:
    def __init__(self, ruta_datos, min_frec_correccion=1000):
        self.frec = {w: max(1, int(f * 1e9))
                     for w, f in wordfreq.get_frequency_dict("es").items() if w.isalpha()}
        self.min_frec = min_frec_correccion
        self.completar_con_espacio = True
        # Índice para completar sin importar las tildes: (base, palabra)
        self.indice = sorted((sin_tildes(w), w) for w in self.frec)
        self._rangos = {}
        # Variantes con tilde de cada palabra: "mas" -> ["más"], "cancion" -> ["canción"]
        self.con_tilde = {}
        self.tilde_raras = {}     # menos usadas: "camaleon" -> "camaleón" (se comprueba al usarla)
        for w, c in self.frec.items():
            b = sin_tildes(w)
            if b != w and c >= self.min_frec:
                self.con_tilde.setdefault(b, []).append(w)
            elif b != w and c >= 30 and c > self.frec.get(self.tilde_raras.get(b), 0):
                self.tilde_raras[b] = w
        for lista in self.con_tilde.values():
            lista.sort(key=lambda x: -self.frec[x])
        self.win = None
        try:
            from ortografia_windows import OrtografiaWindows
            ow = OrtografiaWindows("es-ES")
            self.win = ow if ow.disponible else None
        except Exception:
            pass
        if self.win:   # fuera tildes mal puestas que circulan en internet ("màs", "tambíen")
            for b in list(self.con_tilde):
                self.con_tilde[b] = [v for v in self.con_tilde[b] if self.win.correcta(v)]
                if not self.con_tilde[b]:
                    del self.con_tilde[b]
        # Para corregir "cancion" -> "canción": la variante más usada
        self.por_base = {b: l[0] for b, l in self.con_tilde.items()}
        self.ruta = ruta_datos
        self.usuario = {}      # palabra -> veces usada
        self.bigramas = {}     # palabra anterior -> {siguiente: veces}
        self.trigramas = {}    # "dos anteriores" -> {siguiente: veces}
        self.emojis_usuario = {}  # palabra -> {emoji: veces que lo elegiste}
        self.propios = {}         # nombre en minúscula -> {"forma": "Keyla", "veces": n}
        self.propios_cache = {}
        self._indice_en = None
        self.protegidas = set()  # palabras que el usuario no quiere que se corrijan
        self._erratas = {}
        self._encliticos, self._muy_comunes = {}, None
        # aprendido al momento de lo que tú arreglas a mano:
        self.errores = {}        # "tinda" (o "anterior esta") -> {"a": "tienda", "n": veces}
        self.elegidas = {}       # "anterior|pre" o "|pre" -> {palabra elegida: veces}
        self.reesc_no = {}       # reescrituras hacia atrás que deshiciste -> veces
        self.cambios = False
        self.cargar()
        for w in self.usuario:          # dejar listas tus palabras: la barra va más rápida
            sin_tildes(w)

    # ---------- datos del usuario ----------
    def cargar(self):
        try:
            with open(self.ruta, encoding="utf-8") as f:
                d = json.load(f)
            self.usuario = d.get("palabras", {})
            self.bigramas = d.get("bigramas", {})
            self.trigramas = d.get("trigramas", {})
            self.emojis_usuario = d.get("emojis", {})
            self.propios = d.get("propios", {})
            # nada protegido que vaya contra la ortografía ("cancion")
            self.protegidas = {w for w in d.get("protegidas", [])
                               if not self.falta_ortografia(w) and not self.es_errata(w)}
            self.errores = d.get("errores", {})
            self.elegidas = d.get("elegidas", {})
            r = d.get("reesc_no", {})
            self.reesc_no = r if isinstance(r, dict) else {k: 1 for k in r}
        except (OSError, ValueError):
            pass

    def guardar(self):
        if not self.cambios:
            return
        os.makedirs(os.path.dirname(self.ruta), exist_ok=True)
        tmp = self.ruta + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"palabras": self.usuario, "bigramas": self.bigramas,
                       "trigramas": self.trigramas, "emojis": self.emojis_usuario,
                       "propios": self.propios,
                       "protegidas": sorted(self.protegidas),
                       "errores": self.errores, "elegidas": self.elegidas,
                       "reesc_no": self.reesc_no}, f, ensure_ascii=False)
        os.replace(tmp, self.ruta)
        self.cambios = False

    def aprender(self, palabra, anterior=None):
        """Aprende la palabra y lo que suele ir delante. `anterior` puede ser
        una palabra ("mueble") o las dos anteriores ("el mueble")."""
        w = palabra.lower()
        if " " in w:                               # "hola como": aprender cada una
            previas = (anterior or "").lower().split()
            for parte in w.split():
                self.aprender(parte, " ".join(previas[-2:]) or None)
                previas.append(parte)
            return
        if not PALABRA_RE.fullmatch(w) or len(w) > 30:
            return
        self.usuario[w] = self.usuario.get(w, 0) + 1
        if anterior:
            ant = anterior.lower().split()
            sig = self.bigramas.setdefault(ant[-1], {})
            sig[w] = sig.get(w, 0) + 1
            if len(ant) >= 2:                      # frases de 3 palabras
                sig = self.trigramas.setdefault(" ".join(ant[-2:]), {})
                sig[w] = sig.get(w, 0) + 1
        self.cambios = True

    def falta_ortografia(self, w):
        """¿Le falta la tilde (o la ñ) que exige la RAE? "cancion", "tambien",
        "diseno". Eso nunca se aprende como bueno aunque lo deshagas."""
        w = w.lower()
        if " " in w:
            return any(self.falta_ortografia(x) for x in w.split())
        if self.por_base.get(w) and w != self.por_base[w]:
            if self.win:
                return not self.win.correcta(w)
            return self.falta_tilde(w)
        rara = self.tilde_raras.get(w)
        if rara and self.win and self.win.correcta(rara):
            return not self.win.correcta(w)
        return bool(self.tilde_enclitico(w))

    def tilde_enclitico(self, w):
        """"descargalos" -> "descárgalos": verbo con pronombre pegado que solo
        existe con tilde y no está en el diccionario de frecuencias."""
        if not self.win or len(w) < 6 or not ENCLITICO_RE.match(w):
            return None
        if w not in self._encliticos:
            r = None
            if not self.win.correcta(w) and self.frec.get(w, 0) < RARA and self.frec_ingles(w) < 500:
                validas = [c for i, ch in enumerate(w) if ch in "aeiou"
                           for c in [w[:i] + TILDES[ch] + w[i + 1:]] if self.win.correcta(c)]
                r = validas[0] if len(validas) == 1 else None
            if len(self._encliticos) > 20000:
                self._encliticos.clear()
            self._encliticos[w] = r
        return self._encliticos[w]

    def tilde_esdrujula(self, w, anterior):
        """"este numero" -> "número", "de la pagina" -> "página", "por ultimo" ->
        "último". "él la practica", "yo publico" se quedan: ahí sí es verbo."""
        v = self.por_base.get(w)
        if (not v or v == w or not anterior or w in self.protegidas
                or not ESDRUJULA_RE.search(v) or self.frec[v] < 3 * self.frec.get(w, 0)):
            return None
        ant = anterior.lower().split()
        a, previa = ant[-1], (ant[-2] if len(ant) > 1 else "")
        fem, masc = v.rstrip("s").endswith("a"), v.rstrip("s").endswith("o")
        if (a in PREP_TILDE or a in DET_AMBOS or (a in DET_MASC and not fem)
                or (a in DET_FEM and not masc)
                or (a in ARTICULOS_O_PRONOMBRE and (previa in PREP_TILDE or v in VERBO_RARO))):
            return v
        return None

    def dedo_comun(self, w, puesta):
        """Si lo que se iba a poner es poco usado y hay una palabra comunísima a un
        solo error de dedo, esa: "lod" -> los (no lodo), "pra" -> para (no par)."""
        if (not 3 <= len(w) <= 5 or not w.isalpha() or self.frec.get(puesta, 0) >= 150000
                or self.usuario.get(puesta, 0) >= 2):
            return None
        completa = sin_tildes(puesta).startswith(sin_tildes(w))
        if completa and len(w) > 3:
            return None                           # "parq" -> parque
        if self._muy_comunes is None:
            self._muy_comunes = [x for x, f in self.frec.items() if f >= MUY_COMUN and len(x) >= 3]
        b, mejor = sin_tildes(w), None
        for x in self._muy_comunes:
            s = sin_tildes(x)
            if abs(len(s) - len(b)) > 1 or osa(b, s) != 1 or self.frec[x] < 30 * self.frec.get(puesta, 0):
                continue
            if len(s) == len(b):
                dif = [(p, q) for p, q in zip(b, s) if p != q]
                if len(dif) == 1 and dif[0][1] not in VECINAS.get(dif[0][0], ()):
                    continue                      # letras lejanas: no es el dedo
            elif len(s) < len(b) and completa:
                continue
            if mejor is None or self.frec[x] > self.frec[mejor]:
                mejor = x
        return mejor

    def _al_reves(self, w, comp):
        """Rara + dos letras al revés de una palabra mucho más usada que el
        completado: "mediad" -> "medida" (no "mediados")."""
        if len(w) < 4 or self.corriente(w) or not self.corriente(comp):
            return None
        for i in range(len(w) - 1):
            c = w[:i] + w[i + 1] + w[i] + w[i + 2:]
            if (c != w and self.frec.get(c, 0) >= COMUN
                    and self.frec.get(c, 0) > 2 * self.frec.get(comp, 0)):
                return c
        return None

    def es_errata(self, w):
        return bool(self.errata_de(w))

    def errata_de(self, w):
        """"queiro", "croe", "mejro": dos letras al revés de una palabra muy
        corriente que Windows no acepta. Casi seguro un error de dedo."""
        w = w.lower()
        if w in self._erratas:
            return self._erratas[w]
        r = None
        if self.win and len(w) >= 3 and not self.win.correcta(w):
            for i in range(len(w) - 1):
                c = w[:i] + w[i + 1] + w[i] + w[i + 2:]
                if c != w and self.frec.get(c, 0) >= COMUN and self.win.correcta(c):
                    r = c
                    break
            if r is None and len(w) >= 6:
                # dos pares al revés de una palabra muy usada: "priemor" -> primero
                for i in range(len(w) - 1):
                    for j in range(i + 2, len(w) - 1):
                        c = (w[:i] + w[i + 1] + w[i] + w[i + 2:j]
                             + w[j + 1] + w[j] + w[j + 2:])
                        if (c != w and self.frec.get(c, 0) >= 200000
                                and self.win.correcta(c)):
                            r = c
                            break
                    if r:
                        break
        if len(self._erratas) > 20000:
            self._erratas.clear()
        self._erratas[w] = r
        return r

    def proteger(self, palabra):
        w = palabra.lower()
        if self.falta_ortografia(w) or self.es_errata(w):
            return                                # va contra la ortografía: no
        self.protegidas.add(w)
        self.errores.pop(w, None)
        self.usuario[w] = self.usuario.get(w, 0) + 2
        self.cambios = True

    # ---------- aprender al momento de lo que arreglas tú ----------
    VECES_APRENDER = 2
    # el/él, se/sé, tu/tú...: las dos existen y la tilde depende de la frase
    # ("con él" / "con el botón", "no sé" / "no se cobra"). Eso lo decide la
    # gramática (RAE), nunca lo aprendido por costumbre.
    DIACRITICAS = {"el", "se", "tu", "mi", "si", "de", "te", "mas", "aun", "solo",
                   "que", "como", "cuando", "donde", "quien", "cual", "cuanto",
                   "cuanta", "cuantos", "cuantas", "quienes", "cuales"}

    def _diacritica(self, mal, bien):
        return mal in self.DIACRITICAS and sin_tildes(bien) == mal

    def aprender_error(self, mal, bien, anterior=None, peso=1):
        """Lo arreglaste a mano: "tinda" -> "tienda". A la segunda vez (o a la
        primera si deshiciste una corrección para ponerlo) ya lo hace solo.
        Con `anterior` vale solo en ese contexto ("esta" -> "está" tras "como")."""
        mal, bien = mal.lower(), bien.lower()
        if (not mal or mal == bien or not PALABRA_RE.fullmatch(mal) or len(mal) > 30
                or self._diacritica(mal, bien)):
            return
        if (not PALABRA_RE.fullmatch(bien.replace(" ", "")) or self.falta_ortografia(bien)
                or self.es_errata(bien)):
            return                                # nunca aprender una falta de ortografía
        k = f"{anterior.split()[-1].lower()} {mal}" if anterior else mal
        e = self.errores.get(k)
        if e and e["a"] == bien:
            e["n"] += peso
        else:
            self.errores[k] = {"a": bien, "n": peso}
        if not anterior:
            self.protegidas.discard(mal)
        if len(self.errores) > 5000:                    # olvidar los de una sola vez
            for x in [x for x, v in self.errores.items() if v["n"] < 2][:1000]:
                self.errores.pop(x)
        self.cambios = True

    def error_aprendido(self, w, anterior=None):
        if anterior:
            e = self.errores.get(f"{anterior.split()[-1].lower()} {w}")
            if e and e["n"] >= self.VECES_APRENDER and not self._diacritica(w, e["a"]):
                return e["a"]
        e = self.errores.get(w)
        if not e or e["n"] < self.VECES_APRENDER:
            # (no hay regla general para palabras que existen: "perno" no es "pero")
            return {"qe": "que", "quero": "quiero"}.get(w) if w not in self.protegidas else None
        # "esta" y "está" existen las dos: cambiarla siempre rompería "en esta casa".
        # Sin la palabra anterior no se decide; de eso se encarga la gramática.
        if sin_tildes(e["a"]) == sin_tildes(w) and not self.falta_ortografia(w) and (
                self.win.correcta(w) if self.win else w in self.frec):
            return None
        return e["a"]

    def registrar_eleccion(self, escrito, palabra, anterior=None):
        """Elegiste `palabra` en la barra tras escribir `escrito`: a la segunda
        vez sale primera (F1 y amarillo)."""
        e, p = escrito.lower(), palabra.lower()
        if (not e or e == p or not PALABRA_RE.fullmatch(p.replace(" ", ""))
                or self.falta_ortografia(p)):
            return
        claves = ["|" + e]
        if anterior:
            claves.append(f"{anterior.split()[-1].lower()}|{e}")
        for k in claves:
            d = self.elegidas.setdefault(k, {})
            d[p] = d.get(p, 0) + 1
        self.cambios = True

    def eleccion(self, escrito, anterior=None):
        e = escrito.lower()
        claves = ([f"{anterior.split()[-1].lower()}|{e}"] if anterior else []) + ["|" + e]
        for k in claves:
            d = self.elegidas.get(k)
            if d:
                p = max(d, key=d.get)
                if d[p] >= self.VECES_APRENDER and not self._diacritica(e, p):
                    return p
        return None

    @staticmethod
    def _clave_reesc(de, a):
        return (" ".join(PALABRA_RE.findall(de.lower())) + ">"
                + " ".join(PALABRA_RE.findall(a.lower())))

    def rechazar_reesc(self, de, a):
        if self.falta_ortografia(" ".join(PALABRA_RE.findall(de))):
            return                                # lo que dejaste tiene una falta: no
        k = self._clave_reesc(de, a)
        self.reesc_no[k] = self.reesc_no.get(k, 0) + 1
        self.cambios = True

    def reesc_bloqueada(self, de, a):
        return self.reesc_no.get(self._clave_reesc(de, a), 0) >= self.VECES_APRENDER

    def entrenar_texto(self, texto):
        """Aprende el estilo a partir de un texto ya escrito por el usuario."""
        for frase in re.split(r"[.!?¿¡\n]+", texto):
            previas = []
            for w in PALABRA_RE.findall(frase):
                self.aprender(w, " ".join(previas[-2:]) or None)
                previas.append(w.lower())

    # ---------- consultas ----------
    def falta_tilde(self, w):
        """"cancion", "tambien": formas sin tilde mucho menos usadas que con tilde."""
        v = self.por_base.get(w)
        return bool(v) and self.frec[v] > 3 * self.frec.get(w, 0)

    def conocida(self, w):
        """¿Está bien escrita? (solo cuentan tus palabras si las elegiste tú en la barra,
        así una errata repetida no se queda como buena)."""
        if w in self.protegidas:
            return True
        # palabra real que tú usas a menudo ("claude"), aunque Windows no la tenga
        # (pero escribir mucho "rapido" sin tilde no la vuelve correcta)
        if (self.usuario.get(w, 0) >= 3 and self.frec.get(w, 0) >= RARA
                and not self.falta_ortografia(w) and not self.es_errata(w)):
            return True
        if self.win:
            if self.win.correcta(w):
                # existe, pero casi nadie la usa así: "anos" (años), "sueno" (sueño)
                v = self.por_base.get(w)
                if (v and self.frec.get(v, 0) > 60 * max(1, self.frec.get(w, 0))
                        and self.usuario.get(w, 0) < 2):
                    return False
                return True
            # jerga muy usada que Windows no tiene: "jaja", "ok"...
            return self.frec.get(w, 0) >= COMUN and not self.falta_tilde(w)
        return w in self.frec and not self.falta_tilde(w)

    def puntos(self, w, anterior=None):
        """Tu forma de escribir pesa mucho más que el diccionario general."""
        p = math.log1p(self.frec.get(w, 0)) + 7.0 * math.log1p(self.usuario.get(w, 0))
        if anterior:
            ant = anterior.split()
            p += 8.0 * math.log1p(self.bigramas.get(ant[-1], {}).get(w, 0))
            if len(ant) >= 2:
                p += 10.0 * math.log1p(self.trigramas.get(" ".join(ant[-2:]), {}).get(w, 0))
        return p

    def correccion(self, palabra, anterior=None):
        """Devuelve la palabra corregida o None si no hace falta."""
        w = palabra.lower()
        if len(w) < 2 or self.conocida(w):
            return None
        b = sin_tildes(w)
        if b in self.por_base:            # solo faltaban tildes / ñ
            return self.por_base[b]
        if self.win:                      # corrector de Windows: muy fiable
            # la más parecida ("usaer" -> usar, no usier), luego la más usada
            cands = [s.lower() for s in self.win.sugerir(w, 4)]
            cands = [s for s in cands if " " not in s and distancia(w, s) <= 2]
            if not cands:
                return None
            return min(cands, key=lambda s: (osa(sin_tildes(w), sin_tildes(s)),
                                             -self.puntos(s, anterior)))
        letras = "abcdefghijklmnñopqrstuvwxyzáéíóúü"
        partes = [(w[:i], w[i:]) for i in range(len(w) + 1)]
        ediciones = ({a + b[1:] for a, b in partes if b}
                     | {a + b[1] + b[0] + b[2:] for a, b in partes if len(b) > 1}
                     | {a + c + b[1:] for a, b in partes if b for c in letras}
                     | {a + c + b for a, b in partes for c in letras})
        candidatos = [c for c in ediciones
                      if self.frec.get(c, 0) >= self.min_frec or c in self.protegidas]
        if not candidatos:
            return None
        return max(candidatos, key=lambda c: self.puntos(c, anterior))

    def corregir_numero(self, palabra, anterior=None):
        """"pal4bra" -> "palabra", "c0cina" -> "cocina": un número colado en medio.
        Prueba a quitarlo o a cambiarlo por una letra (mejor si es la tecla de encima)."""
        w = palabra.lower()
        digitos = [i for i, ch in enumerate(w) if ch.isdigit()]
        if len(digitos) != 1 or not 0 < digitos[0] < len(w) - 1 or len(w) < 4:
            return None
        i = digitos[0]
        cerca = DIGITO_CERCA.get(w[i], "")
        cands = {w[:i] + w[i + 1:]: 0.0}
        for c in "abcdefghijklmnñopqrstuvwxyzáéíóú":
            cands[w[:i] + c + w[i + 1:]] = 3.0 if c in cerca else 0.0
        validas = {c: extra + self.puntos(c, anterior) for c, extra in cands.items()
                   if self.conocida(c) and (c in self.frec or c in self.protegidas)}
        if validas:
            return aplicar_mayus(palabra, max(validas, key=validas.get))
        return None

    def _fuerte(self, x):
        """Palabra corriente y bien escrita (para partir palabras unidas)."""
        if len(x) == 1 and x not in "aeoyu":
            return False
        if not self.conocida(x):
            return False
        return self.frec.get(x, 0) >= COMUN or self.usuario.get(x, 0) >= 3

    def separar(self, w, anterior=None):
        """"holacomo" -> "hola como", "porfavor" -> "por favor", "dela" -> "de la"."""
        if len(w) < 4:
            return None
        r = self._partir(w, anterior, 3)
        return r[0] if r and " " in r[0] else None

    def _partir(self, w, anterior, max_partes):
        """Mejor forma de partir w en hasta max_partes palabras corrientes:
        (texto, puntos medios) o None. "alomejor" -> "a lo mejor"."""
        mejor = None
        if self._fuerte(w):
            mejor = (w, self.puntos(w, anterior))
        if max_partes > 1:
            for i in range(1, len(w)):
                a = w[:i]
                if not self._fuerte(a):
                    continue
                resto = self._partir(w[i:], a, max_partes - 1)
                if resto:
                    # media por palabra, y un poco de castigo por cada corte
                    n = resto[0].count(" ") + 2
                    p = (self.puntos(a, anterior) + resto[1] * (n - 1)) / n - 1.0
                    if mejor is None or p > mejor[1]:
                        mejor = (f"{a} {resto[0]}", p)
        return mejor

    def arreglo_p(self, w):
        """La p está junto a la tecla de tilde: "intentpe"/"intentpé" -> "intenté",
        y al revés, la tilde en lugar de la p: "ára" -> "para", "ues" -> no."""
        for i, ch in enumerate(w):
            if ch == "p" and 0 < i < len(w) - 1 and w[i + 1] in TILDES:
                cand = w[:i] + TILDES[w[i + 1]] + w[i + 2:]
                if self.conocida(cand):
                    return cand
        for i, ch in enumerate(w):
            if ch in "áéíóú":
                cand = w[:i] + "p" + sin_tildes(ch) + w[i + 1:]
                if self.frec.get(cand, 0) >= COMUN and self.conocida(cand):
                    return cand
        return None

    # nunca se pone por corrección o completado ("la cona" no es "la coña")
    NO_PONER = {"coña", "coño", "coños", "polla", "pollas", "puta", "putas", "puto",
                "putos", "mierda", "culo", "culos", "verga", "vergas", "pene", "penes",
                "teta", "tetas", "cagar", "follar", "joder", "marica", "maricón",
                "zorra", "zorras", "pendejo", "pendeja", "huevón", "gonorrea"}

    def reemplazo(self, palabra, anterior=None):
        r = self._reemplazo(palabra, anterior)
        if r and r.lower() != palabra.lower() and any(
                x in self.NO_PONER for x in r.lower().split()):
            return None
        return r

    def _reemplazo(self, palabra, anterior=None):
        """Lo que pondrá la barra espaciadora en lugar de lo escrito (o None).
        Si la palabra ya está bien escrita, siempre se deja como está."""
        w = palabra.lower()
        if len(w) < 2:
            return None
        if w in ("mama", "papa", "mamas") and anterior and anterior.split()[-1].lower() in (
                "mi", "tu", "su", "mis", "tus", "sus", "nuestra", "nuestro", "vuestra", "vuestro"):
            return {"mama": "mamá", "papa": "papá", "mamas": "mamás"}[w]   # "papas": comida
        esdrujula = self.tilde_esdrujula(w, anterior)
        if esdrujula:
            return esdrujula
        aprendido = self.error_aprendido(w, anterior)    # lo arreglaste tú antes
        if aprendido:
            return self._forma(aprendido)
        if not self.conocida(w):
            elegida = self.eleccion(w, anterior)      # la que sueles elegir en la barra
            if elegida:
                return elegida
        if self.falta_ortografia(w) and w not in self.protegidas:
            # solo existe con tilde: "nina" -> "niña" (no "Nina"); pero si es un
            # nombre con tilde, el nombre: "canada" -> "Canadá" (no "cañada")
            nombre = self.nombre_propio(w) if palabra.islower() else None
            if nombre and nombre.lower() != w and sin_tildes(nombre.lower()) == w:
                return nombre
            tilde = self.por_base.get(w) or self.tilde_raras.get(w) or self.tilde_enclitico(w)
            if w in self.con_tilde and self.dudosa(w, tilde, self.con_tilde[w], True):
                return None                       # "envio": envío o envió, que elijas tú
            if nombre and nombre.lower() == w and self.frec.get(tilde, 0) < FREC_CORREGIR:
                return nombre                     # "ana" -> "Ana" (no la rarísima "aña")
            return self._forma(tilde)
        if palabra.islower():                     # nombres propios con mayúscula
            nombre = self.nombre_propio(w)
            if nombre:
                # "aldo" -> "lado": letras al revés de una palabra muy corriente,
                # salvo que ese nombre lo escribas tú con mayúscula
                if self.propios.get(w, {}).get("veces", 0) < 2 and self.errata_de(w):
                    return self.errata_de(w)
                return nombre
        en_ctx = self.contexto_ingles(anterior)
        if en_ctx:
            # frase en inglés: palabras inglesas se dejan, "i" -> "I", errores en inglés
            if w == "i":
                return "I"
            if self.frec_ingles(w) >= 1000 or self.conocida(w):
                return None
            corr = self.correccion_ingles(w)
            if corr:
                return corr
            comp = self.completar_ingles(w, 1) if self.completar_con_espacio else []
            return comp[0] if comp and len(w) >= 3 else None
        if self.es_ingles(w) and not self.conocida(w) and w not in self.por_base:
            return None                           # palabra inglesa suelta: no "corregirla"
        if (palabra != w and self.frec.get(w, 0) >= self.min_frec and w not in self.por_base
                and self.win and self.win.correcta(palabra)):
            return None                           # nombre propio escrito así: "Claude"
        if self.conocida(w):
            # palabra válida pero rarísima que casi seguro es el comienzo de otra
            if self.completar_con_espacio and w not in self.protegidas and len(w) >= 3:
                comp = self.completar(w, anterior, 1)
                if comp:
                    c = comp[0]
                    if self.usuario.get(w, 0) < 2 and self._al_reves(w, c):
                        return self._al_reves(w, c)   # "mediad" -> medida
                    fw, fc = self.frec.get(w, 0), self.frec.get(c, 0)
                    # "mayu", "mayus": existen pero casi nadie las escribe
                    if fw < RARA and self.usuario.get(w, 0) < 2 and (
                            (fc >= self.min_frec and fc >= 10 * fw)
                            or self.usuario.get(c, 0) >= 2):
                        return c
                    # tú nunca escribes "pal"/"pala", pero "palabra" la usas mucho
                    if self.usuario.get(w, 0) == 0 and self.usuario.get(c, 0) >= 5:
                        return c
            return None
        b = sin_tildes(w)
        if b in self.por_base:                    # solo faltaba la tilde: "rapido" -> "rápido"
            if self.dudosa(w, self.por_base[b], self.con_tilde[b], True):
                return None                       # "envio": envío o envió, que elijas tú
            return self.por_base[b]
        rara = self.tilde_raras.get(b)            # menos usada: "camaleon" -> "camaleón"
        if rara and b == w and self.win and self.win.correcta(rara):
            return rara
        arreglo = self.arreglo_p(w)               # la p junto a la tilde: "intentpe"
        if arreglo:
            return arreglo
        for mal, bien in (("iedn", "iendo"), ("adn", "ando")):
            if len(w) >= 6 and w.endswith(mal):   # "funcionadn" -> "funcionando"
                cand = w[:-len(mal)] + bien
                if self.frec.get(cand, 0) >= FREC_CORREGIR and self.conocida(cand):
                    return cand
        errata = self.errata_de(w)                # dos letras al revés: "queiro"
        if errata:
            return self.dedo_comun(w, errata) or errata
        # anglicismos de uso diario ("reels", "streamer", "gamer") y plurales de
        # palabras que existen ("tiktoks"): no "corregirlos" a otra cosa
        if self.frec_ingles(w) >= 500:
            return None
        if (len(w) >= 5 and w.endswith("s") and w[-2] not in "aeiouáéíóús"
                and (self.frec_ingles(w[:-1]) >= 500
                     or self.frec.get(w[:-1], 0) >= self.min_frec)):
            return None                           # plural a la inglesa: "tiktok" + s
        separada = self.separar(w, anterior)
        if separada:
            trozos = separada.split()             # "lapagina" -> "la página"
            separada = " ".join([trozos[0]] + [self.tilde_esdrujula(y, x) or y
                                               for x, y in zip(trozos, trozos[1:])])
            comp = self.completar(w, anterior, 1) if self.completar_con_espacio else []
            if comp and self.usuario.get(comp[0], 0) >= 2:
                return comp[0]                    # una palabra tuya que empieza así
            a, b = separada.split(" ", 1)
            cerca = self.una_letra(w)             # "teclaro" -> teclado, no "te claro"
            lejana = cerca and len(cerca) == len(w) and not any(
                q in VECINAS.get(p, ()) for p, q in zip(w, sin_tildes(cerca)) if p != q)
            if (lejana and a in FUNCIONALES and len(b) >= 3
                    and self.frec.get(b, 0) >= COMUN):
                return separada                   # "quelos" -> "que los", no "vuelos"
            if cerca and cerca != b:              # ("aveces": "a veces", no "veces")
                if self.win and self.dudosa(w, cerca, self.win.sugerir(w)[:6]):
                    return None                   # "quieroe": quiero o quiere
                return cerca
            if self.bigramas.get(a, {}).get(b.split()[0], 0) >= 2:
                return separada                   # tú lo escribes así separado
            partes = separada.split()
            if (a in UNIDAS and self.frec.get(partes[1], 0) >= COMUN) or all(
                    len(x) >= 2 and self.frec.get(x, 0) >= COMUN for x in partes):
                return separada                   # "aveces" -> "a veces", "holacomo"
            return None                           # "los to": mejor no tocarla
        if self.completar_con_espacio:
            comp = self.completar(w, anterior, 1)
            vuelta = comp and self._al_reves(w, comp[0])
            if vuelta:
                return vuelta                     # "mediad" -> medida, no "mediados"
            if comp and self.corriente(comp[0]):
                # solo faltaba la última letra: "proveedo" -> proveedor, no proveedores
                for corta in self.completar(w, anterior, 5)[1:]:
                    if (len(corta) == len(w) + 1 and comp[0] in (corta + "s", corta + "es")
                            and self.corriente(corta)):
                        return corta
                if len(comp[0]) - len(w) >= 3 and self.dudosa(None, comp[0], self.completar(w, anterior, 4)):
                    return None                   # "encu": encuentra o encuentro
                return self.dedo_comun(w, comp[0]) or comp[0]
        sugeridas = self.win.sugerir(w)[:6] if self.win else []
        # solo faltaba la última letra: "progresio" -> progresión (no "progreso")
        una_mas = [x for x in sugeridas if " " not in x and len(x) == len(w) + 1
                   and sin_tildes(x).startswith(b) and self.corriente(x, FREC_CORREGIR)]
        if len(una_mas) == 1:
            return una_mas[0]
        corr = self.correccion(w, anterior)
        if corr and self.dudosa(w, corr, sugeridas):
            return None                           # "necesits": necesita o necesite
        cerca = corr and osa(sin_tildes(w), sin_tildes(corr)) <= 1
        if corr and cerca and self.corriente(corr, FREC_CORREGIR):
            return self.dedo_comun(w, corr) or corr
        # "palabaa" -> palabra: Windows no la propone (nombres con mayúscula: no)
        dedo = self.un_dedo(w, anterior) if palabra[1:].islower() and (
            palabra.islower() or not anterior) else None
        if dedo:
            return dedo
        if corr and self.corriente(corr, FREC_CORREGIR):
            return self.dedo_comun(w, corr) or corr
        if corr and cerca and len(w) >= 7 and not w.startswith(corr):
            dif = [q in VECINAS.get(p, ()) for p, q in zip(sin_tildes(w), sin_tildes(corr)) if p != q]
            if len(w) != len(corr) or len(dif) == 2 or all(dif):
                return corr                       # larga y casi igual: "discpensador"
        return None

    def dudosa(self, w, elegida, otras, tildes=False):
        """¿Hay otra palabra igual de probable que solo cambia la tilde o la última
        letra ("necesita"/"necesite", "quiero"/"quiere", "envió"/"envío")? Entonces
        mejor no cambiar nada y dejar las dos en la barra. w=None: sin mirar distancia."""
        peso = lambda x: self.frec.get(x, 0) + 200 * self.usuario.get(x, 0)
        e, pe = sin_tildes(elegida), peso(elegida)
        for alt in otras or ():
            if alt == elegida or not alt.isalpha():
                continue
            a = sin_tildes(alt)
            if not ((tildes and a == e) or (a != e and len(a) == len(e) >= 4 and a[:-1] == e[:-1])):
                continue
            if w and osa(sin_tildes(w), a) > osa(sin_tildes(w), e):
                continue
            if peso(alt) * 15 >= pe and peso(alt) >= FREC_CORREGIR:
                return True
        return False

    def un_dedo(self, w, anterior=None):
        """La palabra corriente (o tuya) a un solo error de dedo, sin depender de
        las sugerencias de Windows: "palabaa" -> palabra, "cvotizador" -> cotizador."""
        if len(w) < 5 or not w.isalpha() or self.usuario.get(w, 0) >= 3 or re.fullmatch("[jaeiuhs]+", w):
            return None                           # (tuya, o una risa)
        b, letras = sin_tildes(w), "abcdefghijklmnopqrstuvwxyz"
        ed = set()
        for i in range(len(b) + 1):
            x, y = b[:i], b[i:]
            if y:
                ed.add(x + y[1:])
                # solo la tecla de al lado o una falta típica (b/v, g/j, s/c/z)
                ed.update(x + l + y[1:] for l in letras
                          if l in VECINAS.get(y[0], ()) or x[-1:] == y[0] or y[1:2] == y[0])
            if len(y) > 1:
                ed.add(x + y[1] + y[0] + y[2:])
            ed.update(x + l + y for l in letras)
        ed.discard(b)
        for i, ch in enumerate(b):                # suenan igual: "escoje", "bavetas"
            for l in {"b": "v", "v": "b", "g": "j", "j": "g", "s": "cz", "c": "s", "z": "s"}.get(ch, ""):
                v = b[:i] + l + b[i + 1:]
                if self.usuario.get(v, 0) >= 2 or (self.frec.get(v, 0) >= FREC_CORREGIR
                                                   and self.conocida(v)):
                    return v
        cands = {v for e in ed for v in (e, self.por_base.get(e)) if v
                 and w not in (v + "s", v + "es")     # plural tuyo: "reengrueses"
                 and (self.frec.get(v, 0) >= FREC_CORREGIR and self.conocida(v)
                      or self.usuario.get(v, 0) >= 3)
                 and not self.falta_ortografia(v) and not self.es_errata(v)}
        return max(cands, key=lambda v: self.puntos(v, anterior)) if cands else None

    def corriente(self, w, minimo=None):
        """¿Palabra que se puede poner sola con el espacio? Las rarísimas
        ("etarras", "lantana", "aqueo") solo si las escribes tú a menudo."""
        return (" " in w or self.frec.get(w, 0) >= (minimo or FREC_PONER)
                or self.usuario.get(w, 0) >= 3 or w in self.protegidas)

    def una_letra(self, w):
        """La palabra corriente a una letra de distancia (puesta, quitada,
        cambiada o dos al revés, sin contar tildes), la más usada."""
        if not self.win:
            return None
        b = sin_tildes(w)
        mejor = None
        for s in self.win.sugerir(w, 5):
            s = s.lower()
            if " " in s or self.frec.get(s, 0) < FREC_PONER:
                continue
            if osa(b, sin_tildes(s)) <= 1 and (mejor is None or self.puntos(s) > self.puntos(mejor)):
                mejor = s
        return mejor

    def _por_frec(self, bp):
        """Palabras del diccionario que empiezan por bp, de más a menos usada."""
        r = self._rangos.get(bp)
        if r is None:
            i = bisect.bisect_left(self.indice, (bp, ""))
            j = bisect.bisect_left(self.indice, (bp + "￿", ""))
            r = [w for _, w in self.indice[i:j]]
            r.sort(key=lambda w: -self.frec[w])       # estable: empates por orden alfabético
            if len(self._rangos) > 4000:
                self._rangos.clear()
            self._rangos[bp] = r
        return r

    def completar(self, prefijo, anterior=None, n=3):
        p = prefijo.lower()
        bp = sin_tildes(p)
        con_tilde = bp != p
        plural = self.pide_plural(anterior)

        def vale(w):
            if len(w) <= len(p) or (con_tilde and not w.startswith(p)):
                return False
            # no proponer "tambien" si existe "también"
            return not (self.falta_tilde(w) and w not in self.protegidas)

        # Solo se puntúan a mano las palabras con algo más que su frecuencia
        # (tuyas o del contexto); el resto ya viene ordenado por frecuencia.
        # Antes se puntuaban miles de palabras en cada letra (barra lenta).
        especiales = {}
        ant = anterior.split() if anterior else []
        claves = [w for w, v in self.usuario.items() if v > 0]
        if ant:
            claves += list(self.bigramas.get(ant[-1], {}))
            if len(ant) >= 2:
                claves += list(self.trigramas.get(" ".join(ant[-2:]), {}))
        for w in claves:
            if (w not in especiales and w in self.frec
                    and sin_tildes(w).startswith(bp) and vale(w)):
                especiales[w] = self.puntos(w, anterior)
        for w, veces in self.usuario.items():
            # primero lo barato (¿empieza así?), y solo entonces preguntar a Windows
            if (veces >= 2 and len(w) > len(p) and w not in especiales
                    and not (w in self.frec and vale(w))
                    and (w.startswith(p) if con_tilde else sin_tildes(w).startswith(bp))
                    and (w in self.protegidas or (self.win and self.win.correcta(w))
                         # palabra tuya que Windows no tiene ("wallpanel"), sin faltas
                         or (veces >= 3 and not self.es_errata(w)
                             and not self.falta_ortografia(w)))):
                especiales[w] = self.puntos(w, anterior)
        lista = sorted(especiales.items(), key=lambda x: -x[1])
        resto = ((w, math.log1p(self.frec[w])) for w in self._por_frec(bp)
                 if w not in especiales and vale(w))
        res = []
        for w, _ in heapq.merge(lista, resto, key=lambda x: -x[1]):
            if self.win and sin_tildes(w) != w and not self.win.correcta(w):
                continue                      # tilde mal puesta: "tambíen"
            if (self.win and self.frec.get(w, 0) < COUN_ERRATA and w not in self.protegidas
                    and self.usuario.get(w, 0) < 3 and not self.win.correcta(w)):
                continue                      # erratas que circulan: "creoque", "tambiem"
            res.append(w)
            if len(res) >= (3 * n if plural else n):
                break
        if plural:
            res = self._en_plural(res, p, anterior)
        return res[:n]

    def completar_corta(self, w, anterior=None):
        """Con 1 o 2 letras el espacio solo completa si es casi seguro: no es una
        palabra ("qu", "pr"), y la que sale la escribes tú a menudo ahí (o en
        general) y gana con claridad a la segunda."""
        w = w.lower()
        if not (1 <= len(w) <= 2) or not w.isalpha():
            return None
        if w in CORTAS_REALES or self.usuario.get(w, 0) >= 3 or w in self.protegidas:
            return None                           # "a", "y", "de", "la"... o una tuya ("pa")
        opciones = self.completar(w, anterior, 2)
        if not opciones:
            return None
        c = opciones[0]
        ant = anterior.lower().split()[-1] if anterior else None
        tras = self.bigramas.get(ant, {}).get(c, 0) if ant else 0
        mia = self.usuario.get(c, 0)
        if (tras < 3) if len(w) == 1 else (tras < 2 and mia < 8):
            return None                           # poca costumbre: mejor no (1 letra: solo
                                                  # si la sueles poner justo detrás de esa)
        if len(opciones) > 1:
            o = opciones[1]
            tras2 = self.bigramas.get(ant, {}).get(o, 0) if ant else 0
            if (tras, mia) <= (2 * tras2, 2 * self.usuario.get(o, 0)) and tras <= 2 * tras2:
                return None                       # dos igual de probables
        return c

    def pide_plural(self, anterior):
        """¿Lo siguiente va en plural? "los", "mis", "dos"... o "los muebles" + adjetivo."""
        ant = anterior.lower().split() if anterior else []
        if not ant:
            return False
        if ant[-1] in PIDE_PLURAL:
            return True
        return (len(ant) >= 2 and ant[-2] in PIDE_PLURAL and len(ant[-1]) > 3
                and ant[-1].endswith("s"))

    def plural_de(self, w):
        """mueble -> muebles, canción -> canciones, luz -> luces (si existe)."""
        if w.endswith("s"):
            return None
        if w[-1] in "aeiouáéó":
            opciones = [w + "s"]
        elif w.endswith("z"):
            opciones = [w[:-1] + "ces"]
        else:
            quita = w[:-2] + sin_tildes(w[-2]) + w[-1] if len(w) > 2 else w
            opciones = [quita + "es", w + "es"]
        for o in opciones:
            if self.frec.get(o, 0) >= 200 or self.usuario.get(o, 0) >= 2:
                return o
        return None

    def _en_plural(self, lista, prefijo, anterior=None):
        """Las formas en plural primero (sin repetir): ["mueble", "muerte"] ->
        ["muebles", "muertes", ...]."""
        bp, res = sin_tildes(prefijo), []
        for w in lista:
            pl = self.plural_de(w)
            pl = pl if pl and sin_tildes(pl).startswith(bp) else None
            for x in ((pl, w) if pl else (w,)):
                if x not in res:
                    res.append(x)
        fin = anterior.lower().split()[-1][-2:] if anterior else ""
        genero = fin if fin in ("os", "as") else None    # "las" -> blancas, "los" -> blancos
        return sorted(res, key=lambda x: (0 if genero and x.endswith(genero)
                                          else 1 if x.endswith("s") else 2))

    # ---------- tildes según el contexto (como el iPhone) ----------
    def _es_infinitivo(self, b):
        return (len(b) > 3 and b.endswith(("ar", "er", "ir", "arlo", "erlo", "irlo", "arla",
                                           "erla", "irla", "arle", "erle", "irle", "arse",
                                           "erse", "irse"))
                and self.conocida(b))

    def tilde_indirecta(self, a, b, antes):
        """Pregunta indirecta: "a ver que les", "no sé como", "dime donde".
        a, b en minúscula; antes = las dos palabras anteriores a `a`."""
        if a not in INTERROGATIVOS:
            return None
        prev = (antes or "").lower().split()
        t1, t2 = (prev[-1] if prev else ""), " ".join(prev[-2:])
        a_ver = t2 == "a ver"
        if not (a_ver or t1 in VERBOS_PREGUNTA or t2 in VERBOS_PREGUNTA):
            return None
        if a != "que" or a_ver:
            return INTERROGATIVOS[a]          # "no sé cómo", "a ver qué"
        # "que" detrás de saber/decir... solo es pregunta si sigue un infinitivo
        # ("no sé qué hacer") o "tal"; "sé que vienes" no lleva tilde
        if b == "tal" or self._es_infinitivo(b):
            return "qué"
        return None

    def tilde_tres(self, w0, w1, w2, antes, inicio_frase):
        """"(a ver / dime / al empezar) que te parece" -> "qué te parece".
        Mira dos palabras atrás. Devuelve la nueva w0 o None."""
        a, c, d = w0.lower(), w1.lower(), w2.lower()
        if a != "que" or c not in CLITICOS or d not in VERBOS_OPINION:
            return None
        prev = (antes or "").lower().split()
        t1, t2 = (prev[-1] if prev else ""), " ".join(prev[-2:])
        if inicio_frase or t2 == "a ver" or t1 in VERBOS_PREGUNTA or t2 in VERBOS_PREGUNTA:
            return "qué"
        return None

    def tilde_por_contexto(self, w1, w2, inicio_frase, antes=None):
        """Mirando la palabra siguiente, ¿llevaba tilde la anterior?
        "que tal" -> ("qué", "tal"), "como estas" -> ("cómo", "estás").
        Devuelve (nueva_w1, nueva_w2) o None."""
        a, b = w1.lower(), w2.lower()
        # "no se que/como..." -> "no sé" (del verbo saber)
        prev = (antes or "").lower().split()
        if a == "se" and prev and prev[-1] == "no" and (b in INTERROGATIVOS or b in ACENTUADOS
                                                        or b == "si"):
            return "sé", b
        # "estas aprendiendo" -> "estás aprendiendo" (estar + gerundio o estado)
        if a in VERBO_TILDE and (b.endswith(("ando", "iendo", "yendo")) and len(b) > 5
                                 or b in ESTADOS or (prev and prev[-1] in ("tú", "tu"))):
            return VERBO_TILDE[a], b
        # "tu estas" / "tu eres" -> "tú estás" / "tú eres"
        if a == "tu" and (b in VERBO_TILDE or b in VERBOS_TU):
            return "tú", VERBO_TILDE.get(b, b)
        # "mas rapido" -> "más rápido" (el "mas" que significa "pero" ya casi no se usa)
        if a == "mas" and b not in ("no",):
            return "más", b
        # "aun te falta" -> "aún" (= todavía); "aun así", "ni aun" -> sin tilde
        if a == "aun" and b not in AUN_SIN_TILDE and not (prev and prev[-1] == "ni"):
            return "aún", b
        ind = self.tilde_indirecta(a, b, antes)
        if ind:
            return ind, VERBO_TILDE.get(b, b) if ind != "qué" else b
        if a in INTERROGATIVOS:
            if (a, b) in PAREJAS_SIEMPRE or (inicio_frase and (a, b) in PAREJAS_INICIO):
                return INTERROGATIVOS[a], VERBO_TILDE.get(b, b)
            # lo que tú sueles escribir: "qué" delante de esta palabra y no "que"
            v = INTERROGATIVOS[a]
            con = self.bigramas.get(v, {}).get(b, 0)
            if con >= 2 and con > 2 * self.bigramas.get(a, {}).get(b, 0):
                return v, b
        if a == "i" and self.es_ingles(b):              # "i think" -> "I think"
            return "I", b
        if a in ACENTUADOS and b in VERBO_TILDE:        # "cómo estas" -> "cómo estás"
            return a, VERBO_TILDE[b]
        # concordancia: "eses estilo" -> "ese estilo", "estes dia" -> "este dia"
        aa = sin_tildes(a)                       # "estés" (ya corregida) cuenta como "estes"
        if (aa not in DET_PLURAL and len(b) > 2 and not b.endswith("s")
                and self.frec.get(aa, 0) < 50000      # "algunos cliente": falta la s, no es error
                and aa not in PIDE_PLURAL
                and b not in NO_SUSTANTIVO and self.conocida(b)):
            for corte in (1, 2):
                base = aa[:-corte]
                if aa.endswith("s") and base in DET_SINGULAR:
                    return base, b
        return None

    def tilde_pregunta(self, palabras, completa=True):
        """Al cerrar una pregunta con "?": la palabra interrogativa del principio
        lleva tilde ("Como estas?" -> "Cómo estás?"). Recibe las palabras de la
        frase y devuelve la lista corregida."""
        res = [p.lower() for p in palabras]
        donde = self.inicio_pregunta(res)
        if donde:
            i = donde[1]
            if res[i] in INTERROGATIVOS:
                res[i] = INTERROGATIVOS[res[i]]
                if i + 1 < len(res) and res[i + 1] in VERBO_TILDE:
                    res[i + 1] = VERBO_TILDE[res[i + 1]]
        elif completa and len(res) > 1 and res[-1] in INTERROGATIVOS:
            res[-1] = INTERROGATIVOS[res[-1]]             # "no sabe cuanto?" -> cuánto
        return res

    @staticmethod
    def inicio_pregunta(palabras):
        """¿Dónde empieza la pregunta? Salta lo de entrada ("bueno pero entonces
        cuando nos vemos" -> en "cuando"; "a que hora" -> en "a").
        Devuelve (palabra donde va el "¿", palabra interrogativa) o None."""
        res = [p.lower() for p in palabras]
        i = 0
        while i < len(res) and i < 6 and res[i] in ENTRADA_PREGUNTA:
            i += 1
        if i >= len(res):
            return None
        es_int = lambda w: w in INTERROGATIVOS or w in INTERROGATIVOS.values()
        if res[i] in PREPOSICIONES_PREGUNTA and i + 1 < len(res) and es_int(res[i + 1]):
            q = i + 1                                     # "a que hora", "por que"
        elif es_int(res[i]):
            q = i
        else:
            return None
        s = i
        while s > 0 and res[s - 1] in ("y", "e", "o", "u", "ni"):
            s -= 1                                        # "¿Y dónde...?"
        return s, q

    def cambiar_pareja(self, viejo, nuevo, siguiente):
        """Tras poner la tilde, que lo aprendido diga "qué tal" y no "que tal"."""
        s = siguiente.lower()
        malo = self.bigramas.get(viejo.lower(), {})
        if malo.get(s, 0) > 0:
            malo[s] -= 1
        bueno = self.bigramas.setdefault(nuevo.lower(), {})
        bueno[s] = bueno.get(s, 0) + 1
        self.usuario[nuevo.lower()] = self.usuario.get(nuevo.lower(), 0) + 1
        self.cambios = True

    # ---------- nombres propios: siempre con mayúscula ----------
    def nombre_propio(self, w):
        """"juan" -> "Juan", "bogota" -> "Bogotá", "whatsapp" -> "WhatsApp".
        None si no es un nombre (o si es también palabra común: rosa, paz, luz)."""
        if len(w) < 3 or w in self.protegidas:
            return None
        if w in self.propios_cache:
            return self.propios_cache[w]
        forma = None
        tuyo = self.propios.get(w)
        if tuyo and self.frec.get(w, 0) >= 30000 and self.win and self.win.correcta(w):
            tuyo = None              # palabra corriente ("esta", "busca"): no es un nombre
        if tuyo and tuyo.get("veces", 0) >= 2:
            forma = tuyo["forma"]                       # nombres que tú escribes así
        if not forma:
            forma = _cargar_datos("nombres_datos", "NOMBRES").get(w)
        if not forma and self.win and not self.win.correcta(w):
            # Windows solo la acepta con mayúscula y la propone así
            for s in self.win.sugerir(w, 3):
                if s[:1].isupper() and " " not in s and sin_tildes(s.lower()) == sin_tildes(w):
                    forma = s
                    break
        if len(self.propios_cache) > 5000:
            self.propios_cache.clear()
        self.propios_cache[w] = forma
        return forma

    def propio_visto(self, palabra):
        """La escribiste con mayúscula en mitad de una frase: es un nombre tuyo."""
        w = palabra.lower()
        d = self.propios.setdefault(w, {"forma": palabra, "veces": 0})
        d["forma"] = palabra
        d["veces"] += 1
        self.propios_cache.pop(w, None)
        self.cambios = True

    # ---------- inglés ----------
    def frec_ingles(self, w):
        return _cargar_datos("ingles_datos", "INGLES").get(w.lower(), 0)

    def es_ingles(self, w):
        """Palabra inglesa corriente que no es (o casi no es) española: "the", "house"."""
        w = w.lower()
        fe = self.frec_ingles(w)
        return fe >= 2000 and fe > 3 * self.frec.get(w, 0)

    def contexto_ingles(self, anterior):
        return bool(anterior) and any(self.es_ingles(p) for p in anterior.split()[-2:])

    def completar_ingles(self, prefijo, n=3):
        en = _cargar_datos("ingles_datos", "INGLES")
        if not en:
            return []
        if self._indice_en is None:
            self._indice_en = sorted(en)
        p = prefijo.lower()
        i = bisect.bisect_left(self._indice_en, p)
        j = bisect.bisect_left(self._indice_en, p + "￿")
        cand = [w for w in self._indice_en[i:j] if len(w) > len(p)]
        return sorted(cand, key=lambda w: -(en[w] * (1 + 3 * self.usuario.get(w, 0))))[:n]

    def correccion_ingles(self, w):
        en = _cargar_datos("ingles_datos", "INGLES")
        if not en or w in en:
            return None
        letras = "abcdefghijklmnopqrstuvwxyz"
        partes = [(w[:i], w[i:]) for i in range(len(w) + 1)]
        ediciones = ({a + b[1:] for a, b in partes if b}
                     | {a + b[1] + b[0] + b[2:] for a, b in partes if len(b) > 1}
                     | {a + c + b[1:] for a, b in partes if b for c in letras}
                     | {a + c + b for a, b in partes for c in letras})
        cand = [c for c in ediciones if en.get(c, 0) >= 3000]
        return max(cand, key=en.get) if cand else None

    # ---------- emojis (como el iPhone: el emoji al lado de la palabra) ----------
    def emoji_para(self, palabra):
        """Emoji para esta palabra, o None. Primero el que tú sueles usar con ella."""
        if not palabra or len(palabra) < 2:
            return None
        w = palabra.lower()
        tuyos = self.emojis_usuario.get(w)
        if tuyos:
            return max(tuyos, key=tuyos.get)
        EMOJIS = _cargar_emojis()
        if not EMOJIS:
            return None
        clave = unicodedata.normalize("NFC", "".join(
            c for c in unicodedata.normalize("NFD", w)
            if unicodedata.category(c) != "Mn" or c == "̃"))
        for k in (clave, clave[:-1] if clave.endswith("s") else None,
                  clave[:-2] if clave.endswith("es") else None):
            if k and k in EMOJIS and EMOJIS[k]:
                return EMOJIS[k][0]
        return None

    def aprender_emoji(self, palabra, emoji):
        d = self.emojis_usuario.setdefault(palabra.lower(), {})
        d[emoji] = d.get(emoji, 0) + 1
        self.cambios = True

    def veces_siguiente(self, anterior, palabra):
        """Cuántas veces has escrito `palabra` justo después de `anterior`."""
        if not anterior:
            return 0
        ant = anterior.split()
        w = palabra.lower()
        tri = self.trigramas.get(" ".join(ant[-2:]), {}).get(w, 0) if len(ant) >= 2 else 0
        return max(tri, self.bigramas.get(ant[-1], {}).get(w, 0))

    def siguiente(self, anterior, n=3):
        """Próxima palabra según lo que sueles escribir: primero tus frases
        de 3 palabras, luego las de 2."""
        if not anterior:
            return []
        ant = anterior.split()
        res = []
        for tabla, clave in ((self.trigramas, " ".join(ant[-2:])), (self.bigramas, ant[-1])):
            if tabla is self.trigramas and len(ant) < 2:
                continue
            sig = tabla.get(clave, {})
            for w in sorted(sig, key=sig.get, reverse=True):
                if w not in res:
                    res.append(w)
        return res[:n]

    def sugerencias(self, escrito, anterior=None, n=3):
        """Lista para la barra: corrección primero, luego completados."""
        if not escrito:
            return [self._forma(w) for w in self.siguiente(anterior, n)]
        res = []
        lw = escrito.lower()
        if self.contexto_ingles(anterior):        # frase en inglés: sugerencias en inglés
            primero = self.reemplazo(escrito, anterior)
            if primero:
                res.append(primero)
            for w in self.completar_ingles(escrito, n + 1):
                if w not in res:
                    res.append(w)
            return [aplicar_mayus(escrito, w) for w in res[:n]]
        completados = self.completar(escrito, anterior, n + 1)
        if len(completados) < n and len(escrito) >= 3:
            # nada (o poco) en español: palabras inglesas que empiezan así
            completados += [w for w in self.completar_ingles(escrito, n)
                            if self.es_ingles(w) and w not in completados][:n - len(completados)]
        # primero lo que hará el espacio, para que se vea antes de pulsarlo
        primero = self.reemplazo(escrito, anterior)
        if primero:
            res.append(primero)
        # con y sin tilde: "mas" -> mas / más, "si" -> si / sí
        b = sin_tildes(lw)
        variantes = [v for v in self.con_tilde.get(b, [])
                     if v != lw and len(v) > 1 and self.conocida(v)]
        if b != lw and self.conocida(b) and (self.frec.get(b, 0) >= RARA
                                             or self.usuario.get(b, 0) > 0):
            variantes.append(b)
        if variantes:
            grupo = ([lw] if not primero and self.conocida(lw) else []) + variantes
            # primero la forma que tú más usas (con o sin tilde)
            grupo.sort(key=lambda v: -self.usuario.get(v, 0))
            res += [v for v in grupo if v not in res]
        if (primero and not completados and self.win and not self.conocida(lw)
                and sin_tildes(primero) != b):
            # mal escrita: otras posibilidades de Windows ("vuelfa" -> vuelta, vuelva)
            for s in self.win.sugerir(lw, 4):
                s = s.lower()
                if " " not in s and distancia(lw, s) <= 2 and s not in res:
                    res.append(s)
        for w in completados:
            if w not in res:
                res.append(w)
        if len(res) < n and len(escrito) > 3:
            # palabra ya completa (p. ej. al volver a ella): variantes parecidas
            raiz = escrito[:len(escrito) - 2]
            for w in self.completar(raiz, anterior, n + 3):
                if len(res) >= n:
                    break
                if w != escrito.lower() and w not in res:
                    res.append(w)
        elegida = self.eleccion(escrito, anterior)
        if elegida and elegida != primero:
            # la que sueles elegir: primera (segunda si el espacio pondrá otra)
            res = [x for x in res if x != elegida]
            res.insert(1 if primero else 0, elegida)
        return [aplicar_mayus(escrito, self._forma(w)) for w in res[:n]]

    def _forma(self, w):
        """Cómo se escribe la palabra: los nombres propios con su mayúscula."""
        if w.islower():
            return self.nombre_propio(w) or w
        return w
