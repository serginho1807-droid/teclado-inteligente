"""Lógica de escritura. Recuerda el texto que has escrito y dónde está el
cursor, así al volver a una palabra (Retroceso o flechas) la toma completa
y vuelve a predecir. Escribe por medio de `salida`
(en el programa real es SendInput; en las pruebas, un texto falso)."""
import json
import os
import threading
import time
from difflib import SequenceMatcher
from statistics import median

from motor import (ACENTUADOS, INTERROGATIVOS, PALABRA_RE, aplicar_mayus, distancia,
                   sin_tildes)

ACENTUADOS_TODOS = ACENTUADOS | set(INTERROGATIVOS)

SEPARADORES = set(" .,;:!?¿¡\"()…\n")
FIN_FRASE = set(".!?¿¡\n")
SIGNOS_PEGADOS = set(".,;:!?)…")      # van pegados a la palabra, sin espacio delante
NO_CORREGIR_CON = {"\n"}   # con Enter el mensaje puede haberse enviado ya
MAX_TEXTO = 3000


class Diario:
    """Diario de escritura: guarda en el PC (nunca se envía a ningún sitio) cómo
    escribes, para analizar después qué te obliga a borrar y qué correcciones no
    querías. Se activa con "diario": true en config.json (por defecto apagado).
    
    Un archivo por día en %APPDATA%\\TecladoInteligente\\diario\\AAAA-MM-DD.jsonl,
    una línea JSON por suceso:
      pal      palabra terminada: escrita (w), final (f, distinta si se corrigió)
      reesc    el teclado reescribió hacia atrás (tildes por contexto, gramática)
      rechazo  Retroceso justo después de una corrección
      borrado  tanda de Retrocesos: texto antes de borrar y cómo quedó al terminar
      elige    palabra elegida en la barra (lo escrito, la elegida, posición,
               con qué: F, ctrl, clic, espacio)
      emoji    emoji elegido en la barra
      lat      cada 100 cálculos: ms desde la tecla hasta la barra (p50/p90/máx)
      tarde    espacio tras espacio con la barra aún sin calcular (se perdió el amarillo)
      frase    texto completo al pulsar Enter"""
    def __init__(self, carpeta):
        self.carpeta = os.path.join(carpeta, "diario")
        self.lock = threading.Lock()

    def anotar(self, tipo, **datos):
        datos = {"t": time.strftime("%H:%M:%S"), "e": tipo, **datos}
        try:
            with self.lock:
                os.makedirs(self.carpeta, exist_ok=True)
                ruta = os.path.join(self.carpeta, time.strftime("%Y-%m-%d") + ".jsonl")
                with open(ruta, "a", encoding="utf-8") as f:
                    f.write(json.dumps(datos, ensure_ascii=False) + "\n")
        except OSError:
            pass


class Controlador:
    def __init__(self, motor, salida, cfg, al_cambiar=None, gramatica=None):
        self.m = motor
        self.gramatica = gramatica    # reglas generales de la RAE (puede faltar)
        self.salida = salida          # .reemplazar(n_borrar, texto, n_suprimir)
        self.cfg = cfg
        self.al_cambiar = al_cambiar or (lambda: None)
        self.lock = threading.RLock()
        self.texto = ""               # lo que sabemos que hay alrededor del cursor
        self.cur = 0                  # posición del cursor dentro de self.texto
        self.ultima_corr = None       # (original, corregida)
        self.deshacer = None          # corrección a la que volviste con Retroceso
        self.opciones_corr = False    # barra mostrando opciones de la última corrección
        self.rechazadas = {}          # correcciones a las que volviste para cambiarlas
        self.visibles = []
        self.emoji = None             # emoji que muestra la barra al lado de las palabras
        self.resaltar = False
        self.pausado = False
        self.contrasena = False       # el cuadro activo es de contraseña
        self.campo_vacio = False      # lo avisa la barra: el cuadro de texto está vacío
        self.inicio_campo = False     # self.texto empieza al principio del cuadro/línea
        self.diario = None            # Diario (diario.py) si está activado
        self._borr = None             # tanda de Retrocesos en curso, para el diario
        self.via = None               # con qué se eligió en la barra (lo pone teclado.py)
        self._t_tecla = None          # cuándo se pulsó la última tecla (para medir demora)
        self._lat = []                # demoras (ms) hasta que la barra está calculada
        self._pred = None             # qué mostró la barra en cada letra de la palabra

    # ---------- diario de escritura ----------
    def _d(self, tipo, **datos):
        if self.diario and not (self.pausado or self.contrasena):
            self.diario.anotar(tipo, **datos)
            self._ult = (tipo, datos)

    def _cola(self, n=60):
        return self.texto[max(0, self.cur - n):self.cur]

    def _tecla(self):
        if self.diario:
            self._t_tecla = time.perf_counter()

    def _via(self):
        v, self.via = self.via, None
        return v or "clic"

    def _adivinada(self, a, final):
        """Con cuántas letras la barra ya mostraba la palabra: k1 = primera
        (la del espacio/F1), kn = en cualquier sitio. None = nunca."""
        p = self._pred
        if not p or p["a"] != a:
            return None, None
        f = final.lower()
        k1 = min((k for k, v in p["h"].items() if v and v[0].lower() == f), default=None)
        kn = min((k for k, v in p["h"].items() if f in (x.lower() for x in v)), default=None)
        return k1, kn

    def _medir(self):
        if self._t_tecla is None:
            return
        self._lat.append((time.perf_counter() - self._t_tecla) * 1000)
        self._t_tecla = None
        if len(self._lat) >= 100:
            v = sorted(self._lat)
            self._lat = []
            self._d("lat", p50=round(median(v)), p90=round(v[89]), max=round(v[-1]))

    def _cerrar_borrado(self):
        """Terminaste la palabra tras borrar: anota qué había y cómo quedó."""
        if self._borr:
            b, self._borr = self._borr, None
            try:
                self._aprender_de_borrado(b)
            except Exception:
                pass
            self._d("borrado", antes=b["antes"], despues=self._cola(), n=b["n"],
                    corr=b["corr"], reesc=b["reesc"])

    @staticmethod
    def _dedo(x, y):
        """¿Error de dedo? (letra de más/de menos/cambiada o dos al revés)"""
        if distancia(x, y) <= max(1, len(y) // 4):
            return True
        return (len(x) == len(y) and sum(p != q for p, q in zip(x, y)) == 2
                and sorted(x) == sorted(y))

    def _aprender_de_borrado(self, b):
        """Aprende al momento de lo que acabas de arreglar con Retroceso."""
        if self.pausado or self.contrasena:
            return
        antes = PALABRA_RE.findall(b["antes"])
        despues = PALABRA_RE.findall(self._cola())
        if len(b["antes"]) >= 60:
            antes = antes[1:]
        if len(self._cola()) >= 60:
            despues = despues[1:]
        dl = [w.lower() for w in despues]
        if b.get("reesc"):
            de, a = b["reesc"]
            cambio = [(x.lower(), y.lower()) for x, y in
                      zip(PALABRA_RE.findall(de), PALABRA_RE.findall(a)) if x.lower() != y.lower()]
            if cambio and all(x in dl and y not in dl for x, y in cambio):
                self.m.rechazar_reesc(de, a)        # volviste a dejarlo como estaba
                return
        sm = SequenceMatcher(a=[w.lower() for w in antes], b=dl, autojunk=False)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op != "replace" or i2 - i1 != j2 - j1:
                continue
            for k in range(i2 - i1):
                x, y, j = antes[i1 + k].lower(), dl[j1 + k], j1 + k
                ant = dl[j - 1] if j > 0 else None
                corr = b.get("corr")
                if corr and x == corr[1].lower():
                    o = corr[0].lower()             # deshiciste una corrección
                    if y == o:
                        self.m.proteger(o)
                    elif o.startswith(y):
                        continue                    # borraste de más: no dice nada
                    else:
                        # otra forma de la palabra ("descar" -> descargarla): a la 2.ª vez;
                        # otra palabra distinta: a la primera
                        self.m.aprender_error(o, y, peso=1 if y.startswith(o) else 2)
                elif y.startswith(x) or x.startswith(y):
                    continue                        # estaba a medio escribir
                elif sin_tildes(x) == sin_tildes(y):
                    # le pusiste (o quitaste) la tilde tú
                    self.m.aprender_error(x, y, ant if self.m.conocida(x) else None)
                elif not self.m.conocida(x) and self._dedo(x, y):
                    self.m.aprender_error(x, y)

    # ---------- ayudas sobre el texto ----------
    def _tramo(self):
        """Inicio y fin de la palabra donde está el cursor, y si está 'sucia'
        (pegada a números o símbolos, p. ej. contraseñas o códigos)."""
        t, a, b = self.texto, self.cur, self.cur
        while a > 0 and t[a - 1].isalpha():
            a -= 1
        while b < len(t) and t[b].isalpha():
            b += 1
        sucia = ((a > 0 and t[a - 1] not in SEPARADORES)
                 or (b < len(t) and t[b] not in SEPARADORES)
                 # pegada a un punto sin espacio: web, correo, decimales ("google.com")
                 or (a > 1 and t[a - 1] in ".," and t[a - 2].isalnum()))
        return a, b, sucia

    def _palabra_antes(self, a):
        """(palabra, inicio) justo antes de la posición a, en la misma frase."""
        t, i = self.texto, a
        while i > 0 and not t[i - 1].isalpha():
            if t[i - 1] in FIN_FRASE:
                return None, 0
            i -= 1
        j = i
        while j > 0 and t[j - 1].isalpha():
            j -= 1
        return (t[j:i].lower() or None), j

    def _anterior(self, a):
        """Las dos palabras anteriores ("el mueble"), o una, o None."""
        p1, j = self._palabra_antes(a)
        if not p1:
            return None
        p2, _ = self._palabra_antes(j)
        return f"{p2} {p1}" if p2 else p1

    def _insertar(self, s):
        self.texto = self.texto[:self.cur] + s + self.texto[self.cur:]
        self.cur += len(s)
        if self.cur > MAX_TEXTO:
            self.texto = self.texto[1000:]
            self.cur -= 1000

    def reiniciar_sin_aviso(self):
        self._borr = None
        self.texto, self.cur = "", 0
        self.ultima_corr = self.deshacer = None
        self.opciones_corr = False
        self.espacio_auto = None
        self.inicio_campo = False

    def _opciones_de(self, original, corregida, anterior):
        """Lo que habías escrito primero, luego otras correcciones posibles."""
        otras = self.m.sugerencias(original, anterior, self.cfg["num_sugerencias"] + 2)
        res = [original] + [v for v in otras
                            if v.lower() not in (original.lower(), corregida.lower())]
        return res[:self.cfg["num_sugerencias"]]

    def _palabra_para_emoji(self):
        """La palabra que estás escribiendo, o la que acabas de terminar."""
        a, b, sucia = self._tramo()
        if sucia:
            return None, a, b
        if a < b and b == self.cur:
            return self.texto[a:b], a, b
        if a == b and self.cur > 0 and self.texto[self.cur - 1] == " ":
            p, j = self._palabra_antes(self.cur)
            if p and self.texto[j + len(p):self.cur] == " ":
                return self.texto[j:j + len(p)], j, j + len(p)
        return None, a, b

    def elegir_emoji(self):
        """Escribe el emoji de la barra detrás de la palabra: "pizza 🍕 "."""
        with self.lock:
            e = self.emoji
            if not e:
                return False
            palabra, a, b = self._palabra_para_emoji()
            if not palabra:
                return False
            if getattr(self, "emoji_completa", False) and self.visibles:
                # "piz" + emoji -> completar con la palabra predicha y luego el emoji
                self._elegir_normal(0)
                palabra, a, b = self._palabra_para_emoji()
            elif b == self.cur:                     # aún escribiendo la palabra: cerrarla
                self.salida.reemplazar(0, " ")
                self.fin_palabra(" ")
                palabra, a, b = self._palabra_para_emoji()
            self.salida.reemplazar(0, e + " ")
            self._insertar(e + " ")
            self.espacio_auto = self.cur
            if palabra:
                self.m.aprender_emoji(palabra, e)
            self._d("emoji", palabra=palabra, emoji=e, via=self._via())
            self.emoji = None
        self.al_cambiar()
        return True

    def espacio_predice(self):
        """Espacio justo después de un espacio: escribe la siguiente palabra que
        sueles poner (frases enteras a golpe de espacio). True si lo hizo."""
        with self.lock:
            if (getattr(self, "visibles_para", None) != (self.texto, self.cur)
                    and self.cur > 0 and self.texto[self.cur - 1] == " "):
                self._d("tarde", ant=self._anterior(self.cur))
                self._calcular_palabras()          # la siguiente palabra: solo diccionarios
            if not (self.resaltar and self.visibles
                    and getattr(self, "visibles_para", None) == (self.texto, self.cur)):
                return False                      # barra sin actualizar: no arriesgar
            a, b, _ = self._tramo()
            if a != b or self.cur == 0 or self.texto[self.cur - 1] != " ":
                return False
            self.via = "espacio"
        return self.elegir(0)

    def ver_opciones_correccion(self):
        """Antes el primer Retroceso tras corregir no borraba (solo enseñaba
        opciones) y había que pulsarlo dos veces. Ahora el Retroceso borra el
        espacio normal y el cursor queda al final de la palabra, con las opciones
        (lo que escribiste primero) en la barra. Siempre False: borra normal."""
        return False

    def antes_de_enter(self):
        """Enter con una palabra a medias o mal escrita ("vamos a hac"): la
        completa/corrige antes de que salga el mensaje. True si cambió algo
        (entonces el programa se come ese Enter y lo pulsa después)."""
        # corre dentro del gancho de Windows: si tarda, Windows lo desconecta.
        # Así que no espera al cerrojo y usa lo que ya calculó la barra.
        if not self.lock.acquire(timeout=0.03):
            return False
        try:
            if not self.cfg["autocorregir"]:
                return False
            a, b, sucia = self._tramo()
            w = self.texto[a:self.cur]
            if (sucia or not w or b != self.cur
                    or len(w) < self.cfg["min_letras_autocorregir"]
                    or w.lower() in self.rechazadas):
                return False
            if (w[:1].isupper() and w[1:].islower() and not self._inicio_frase(a)
                    and self._palabra_antes(a)[0] and not self.m.conocida(w.lower())):
                return False                       # un nombre
            cache = getattr(self, "ultimo_reemplazo", None)
            if not cache or cache[0] != (w, self._anterior(a)):
                return False                       # la barra aún no lo calculó
            corr = cache[1]
            if not corr:
                return False
            final = aplicar_mayus(w, corr)
            self.salida.reemplazar(len(w), final)
            self.texto = self.texto[:a] + final + self.texto[self.cur:]
            self.cur = a + len(final)
            return True
        finally:
            self.lock.release()

    # ---------- eventos ----------
    def _inicio_frase(self, pos):
        """¿Empieza aquí una frase? (tras punto y espacio, al principio del
        mensaje o de una línea nueva)."""
        pre = self.texto[:pos]
        q = pre.rstrip(" \t\"(«¿¡")
        if not q:
            return self.inicio_campo
        if q[-1] == "\n":
            return True
        return q[-1] in ".!?" and len(q) < len(pre)

    def letra(self, ch):
        self._tecla()
        self._ult_reesc = None
        with self.lock:
            self.ultima_corr = None
            self.opciones_corr = False
            self.espacio_auto = None
            if not self.texto:
                self.inicio_campo = self.inicio_campo or self.campo_vacio
            empieza_palabra = self.cur == 0 or not self.texto[self.cur - 1].isalpha()
            if (self.cfg.get("mayuscula_inicial", True) and ch.islower()
                    and empieza_palabra and self._inicio_frase(self.cur)):
                ch = ch.upper()
                self.salida.reemplazar(1, ch)      # cambia la letra recién escrita
            self._insertar(ch)
        self.al_cambiar()

    def simbolo(self, ch):
        if ch in SEPARADORES:
            return self.fin_palabra(ch)
        self._ult_reesc = None
        with self.lock:              # número o símbolo: la palabra queda "sucia"
            self.ultima_corr = None
            self.opciones_corr = False
            self.espacio_auto = None
            self._insertar(ch)
        self.al_cambiar()

    def fin_palabra(self, sep):
        self._tecla()
        self._ult_reesc = None
        with self.lock:
            auto = getattr(self, "espacio_auto", None)
            self.espacio_auto = None
            if sep == " " and self.cur > 0 and self.texto[self.cur - 1] in "(¿¡":
                self.salida.reemplazar(1, "")      # "( era" -> "(era": sin espacio tras abrir
                self.al_cambiar()
                return
            if (sep in SIGNOS_PEGADOS and self.cur > 0 and self.texto[self.cur - 1] == " "
                    and (auto == self.cur or (sep in "?!,.)" and self.cur > 1
                                              and self.texto[self.cur - 2].isalpha()))):
                # elegiste una palabra (el teclado puso el espacio) y ahora un signo:
                # "hola ," -> "hola," como en el móvil
                self.texto = self.texto[:self.cur - 1] + self.texto[self.cur:]
                self.cur -= 1
                self.salida.reemplazar(2, sep)
                self._insertar(sep)
                self.ultima_corr = None
                if sep in "?!" and self.cfg.get("tildes_contexto", True):
                    self._tildes_pregunta()
                if sep in "?!" and self.cfg.get("signos_apertura", True):
                    self._signo_apertura(sep)
                if self.gramatica and self.cfg.get("tildes_contexto", True):
                    self._revisar_gramatica(sep in ".?!")
                self.al_cambiar()
                return
            self.ultima_corr = None
            self.opciones_corr = False
            self.espacio_auto = None
            a, b, sucia = self._tramo()
            w = self.texto[a:self.cur]
            al_final = b == self.cur       # no hay letras pegadas a la derecha
            if sucia and al_final:
                # ¿un número colado en medio de la palabra? ("pal4bra")
                i = self.cur
                while i > 0 and self.texto[i - 1].isalnum():
                    i -= 1
                token = self.texto[i:self.cur]
                limpio = i == 0 or self.texto[i - 1] in SEPARADORES
                corr = (self.m.corregir_numero(token, self._anterior(i))
                        if limpio and self.cfg["autocorregir"] and sep not in NO_CORREGIR_CON
                        else None)
                self._insertar(sep)
                if corr:
                    self.salida.reemplazar(len(token) + 1, corr + sep)
                    self.texto = self.texto[:i] + corr + sep + self.texto[self.cur:]
                    self.cur = i + len(corr) + 1
                    self.ultima_corr = (token, corr)
                    self.m.aprender(corr, self._anterior(i))
                    self._d("pal", w=token, f=corr, s=sep)
                self._cerrar_borrado()
                if sep == "\n":
                    self._d("frase", x=self.texto[-500:])
                    self.reiniciar_sin_aviso()
                self.al_cambiar()
                return
            self._insertar(sep)
            if w and al_final and not sucia:
                anterior = self._anterior(a)
                final = w
                if w.lower() in self.rechazadas:
                    # te la corregimos, volviste atrás a cambiarla y la has escrito
                    # otra vez igual: es la que quieres, no tocarla nunca más
                    self.m.proteger(w)
                    self.rechazadas.pop(w.lower())
                elif (w[:1].isupper() and w[1:].islower() and not self._inicio_frase(a)
                      and self._palabra_antes(a)[0] and not self.m.conocida(w.lower())):
                    pass       # con mayúscula en mitad de la frase y desconocida: un nombre
                elif (self.cfg["autocorregir"] and sep not in NO_CORREGIR_CON
                        and (len(w) >= self.cfg["min_letras_autocorregir"]
                             or self.m.error_aprendido(w.lower(), anterior)
                             or self.cfg.get("completar_corta", True))):
                    if (len(w) >= self.cfg["min_letras_autocorregir"]
                            or self.m.error_aprendido(w.lower(), anterior)):
                        corr = self.m.reemplazo(w, anterior)
                    else:                          # 1-2 letras: solo si es casi seguro
                        corr = self.m.completar_corta(w, anterior)
                    if corr:
                        final = aplicar_mayus(w, corr)
                        self.salida.reemplazar(len(w) + 1, final + sep)
                        self.texto = self.texto[:a] + final + sep + self.texto[self.cur:]
                        self.cur = a + len(final) + 1
                        self.ultima_corr = (w, final)
                if final == w or self.m.usuario.get(final.lower(), 0) or self.m.corriente(final.lower()):
                    self.m.aprender(final, anterior)
                if self.diario:
                    k1, kn = self._adivinada(a, final)
                    self._d("pal", w=w, f=final, s=sep, ant=anterior, k1=k1, kn=kn)
                pa = self._palabra_antes(a)[0]
                if (final[:1].isupper() and final[1:].islower() and len(final) > 2
                        and not self._inicio_frase(a) and pa and pa[:1].islower()
                        and not self.texto[:a].rstrip().endswith((".", "!", "?", ":"))):
                    # solo tras una palabra en minúscula de la misma frase: si no
                    # sabemos dónde empieza ("Esta" al principio) no es un nombre
                    self.m.propio_visto(final)     # nombre escrito con mayúscula: aprenderlo
                if self.cfg.get("tildes_contexto", True) and sep != "\n":
                    if not self._espacio_movido(a, w, final):
                        self._tildes_contexto(a, final)
                if final != w:
                    self.corr_previa = (a, final, w)    # por si la siguiente lo aclara
                else:
                    self.corr_previa = None
            if sep in "?!" and self.cfg.get("tildes_contexto", True):
                self._tildes_pregunta()            # "Que bonito!" -> "Qué bonito!"
            if sep in "?!" and self.cfg.get("signos_apertura", True):
                self._signo_apertura(sep)
            if sep != "\n" and self.gramatica and self.cfg.get("tildes_contexto", True):
                self._revisar_gramatica(sep in ".?!")
            self._cerrar_borrado()
            if sep == "\n":                # tras Enter el chat suele vaciarse
                self._d("frase", x=self.texto[-500:])
                self.reiniciar_sin_aviso()
                self.inicio_campo = True   # mensaje o línea nueva: mayúscula
        self.al_cambiar()

    # ---------- tildes según el contexto, corrigiendo hacia atrás ----------
    def _frase_inglesa(self):
        """¿La frase que estás escribiendo va en inglés? (la mitad de sus palabras
        o más son inglesas y no españolas)"""
        import re
        fin = self.cur
        while fin > 0 and self.texto[fin - 1] in ".!?…,;: ":
            fin -= 1                                 # saltar el signo con el que cierras
        i = fin
        while i > 0 and self.texto[i - 1] not in ".!?\n¿¡" and fin - i < 300:
            i -= 1
        palabras = re.findall(r"[^\W\d_]+", self.texto[i:fin])
        if len(palabras) < 2:
            return False
        en = sum(1 for p in palabras if self.m.es_ingles(p))
        return en >= 2 and en * 2 >= len(palabras)

    def _reescribir(self, ini, nuevo):
        """Cambia lo que hay entre ini y el cursor por `nuevo`."""
        n = self.cur - ini
        if n <= 0 or n > 150 or self.texto[ini:self.cur] == nuevo:
            return
        rae = getattr(self, "_regla_rae", False)
        if not rae and self.m.reesc_bloqueada(self.texto[ini:self.cur], nuevo):
            return                                 # ya la deshiciste otras veces
        self.salida.reemplazar(n, nuevo)
        self._ult_reesc = (self.texto[ini:self.cur], nuevo, rae)
        self._d("reesc", de=self.texto[ini:self.cur], a=nuevo, rae=rae)
        self.texto = self.texto[:ini] + nuevo + self.texto[self.cur:]
        self.cur = ini + len(nuevo)

    def _tildes_contexto(self, a, final):
        """"que tal" -> "qué tal": al terminar una palabra, mira si la anterior
        llevaba tilde en este contexto y la corrige aunque ya la hayas pasado."""
        p1, j = self._palabra_antes(a)
        if self._frase_inglesa():
            # frase en inglés: de las reglas solo "i" -> "I"
            if p1 == "i" and self.texto[j:j + 1] == "i" and self.texto[j + 1:a] == " ":
                self._reescribir(j, "I" + self.texto[j + 1:self.cur])
            return
        if not p1:
            return
        if final.isalpha() and not self.m.conocida(final.lower()) and not self.m.es_ingles(final):
            return                              # "esta opocio": primero que se corrija
        fin1 = j + len(p1)
        if self.texto[fin1:a].strip():          # hay una coma u otro signo entre medias
            return
        orig1 = self.texto[j:fin1]
        antes = self._anterior(j) if not self._inicio_frase(j) else None
        self._tildes_tres(j, orig1, a, final)
        if self.texto[j:fin1] != orig1:          # lo anterior cambió de sitio: recalcular
            return
        r = self.m.tilde_por_contexto(orig1, final, self._inicio_frase(j), antes)
        if not r:
            return
        n1, n2 = aplicar_mayus(orig1, r[0]), aplicar_mayus(final, r[1])
        if (n1, n2) == (orig1, final):
            return
        resto = self.texto[a + len(final):self.cur]
        self._reescribir(j, n1 + self.texto[fin1:a] + n2 + resto)
        self.ultima_corr = None
        if n1 != orig1:
            self.m.cambiar_pareja(orig1, n1, n2)

    def _tildes_tres(self, j, w1, a, final):
        """"a ver que les parece" -> "a ver qué les parece": dos palabras atrás."""
        p0, i0 = self._palabra_antes(j)
        if not p0 or self.texto[i0 + len(p0):j].strip():
            return
        orig0 = self.texto[i0:i0 + len(p0)]
        antes = self._anterior(i0) if not self._inicio_frase(i0) else None
        nuevo = self.m.tilde_tres(orig0, w1, final, antes, self._inicio_frase(i0))
        if not nuevo:
            return
        n0 = aplicar_mayus(orig0, nuevo)
        if n0 == orig0:
            return
        self._reescribir(i0, n0 + self.texto[i0 + len(orig0):self.cur])
        self.ultima_corr = None
        self.m.cambiar_pareja(orig0, n0, w1)

    def _espacio_movido(self, a, w2, final):
        """"Creoq ue" -> "Creo que": el espacio cayó una letra antes o después.
        Devuelve True si lo arregló."""
        p1, j = self._palabra_antes(a)
        if not p1 or self.texto[j + len(p1):a] != " ":
            return False
        actual1 = self.texto[j:j + len(p1)]
        o1 = actual1
        cp = getattr(self, "corr_previa", None)
        if cp and cp[0] == j and cp[1] == actual1:
            o1 = cp[2]                               # lo que escribiste de verdad
        o2 = w2
        l1, l2 = o1.lower(), o2.lower()
        solo_tilde = lambda o, f: o.lower() != f.lower() and sin_tildes(o.lower()) == sin_tildes(f.lower())
        if solo_tilde(o2, final) or solo_tilde(o1, actual1):
            return False                             # "y asi" -> "y así", no "ya si"
        if self.m.conocida(l1) and self.m.conocida(l2):
            return False                             # las dos existen: no tocar
        if self.m.conocida(actual1.lower()) and self.m.conocida(l2):
            return False                             # "eleme"->"elementos se": ya quedó bien, no "elem ese"
        if (self.m.conocida(actual1.lower()) and self.m.conocida(final.lower())
                and sorted(final.lower()) == sorted(l2)):
            return False                             # "de lso" -> "de los": letras cambiadas, no "del so"
        opciones = []
        if len(l1) > 1:
            opciones.append((o1[:-1], o1[-1] + o2))  # "Creoq ue" -> "Creo que"
        if len(l2) > 1:
            opciones.append((o1 + o2[0], o2[1:]))    # "Cre oque" -> "Creo que"
        mejor = None
        for n1, n2 in opciones:
            if self.m._fuerte(n1.lower()) and self.m._fuerte(n2.lower()):
                p = self.m.puntos(n1.lower()) + self.m.puntos(n2.lower(), n1.lower())
                if mejor is None or p > mejor[0]:
                    mejor = (p, n1, n2)
        if not mejor:
            return False
        _, n1, n2 = mejor
        resto = self.texto[a + len(final):self.cur]  # el separador
        self._reescribir(j, n1 + " " + n2.lower() + resto)
        self.ultima_corr = None
        self.corr_previa = None
        self.m.aprender(n2, n1)
        return True

    def _signo_apertura(self, sep):
        """En español la pregunta y la exclamación se abren: "¿" "¡".
        "Será que sí?" -> "¿Será que sí?", "Hola, cómo estás?" -> "Hola, ¿cómo estás?"."""
        if self._frase_inglesa():
            return                                   # frase en inglés: reglas del español no
        abre = "¿" if sep == "?" else "¡"
        fin = self.cur - 1
        i = fin
        while i > 0 and self.texto[i - 1] not in ".!?\n¿¡":
            i -= 1
        if i > 0 and self.texto[i - 1] in "¿¡":
            return                                   # ya está abierta
        if i == 0 and not self.inicio_campo:
            return                                   # no sabemos dónde empieza
        frase = self.texto[i:fin]
        if abre in frase or not frase.strip():
            return
        # si hay comas, la pregunta empieza en la parte que lleva el qué/cómo...
        k = i + (len(frase) - len(frase.lstrip()))
        import re
        for m in re.finditer(r",\s*", frase):
            resto = frase[m.end():]
            pal = re.match(r"[^\W\d_]+", resto)
            if pal and (pal.group().lower() in ACENTUADOS_TODOS):
                k = i + m.end()
        # "bueno pero entonces cuándo nos vemos" -> "...entonces ¿cuándo nos vemos?"
        palabras = list(re.finditer(r"[^\W\d_]+", self.texto[k:fin]))
        donde = self.m.inicio_pregunta([p.group() for p in palabras[:9]])
        if donde and donde[0] > 0:
            k += palabras[donde[0]].start()
        self._regla_rae = True                     # signo de apertura: regla de la RAE
        try:
            self._reescribir(k, abre + self.texto[k:self.cur])
        finally:
            self._regla_rae = False

    def _revisar_gramatica(self, cerrada):
        """Reglas generales de la RAE (tilde diacrítica) sobre la frase actual:
        "Ella esta trabajando" -> "Ella está trabajando", "El me dijo" -> "Él me dijo"."""
        if self._frase_inglesa():
            return                                   # frase en inglés: reglas del español no
        i = self.cur
        while i > 0 and self.texto[i - 1] not in ".!?\n¿¡" and self.cur - i < 300:
            i -= 1
        if cerrada:                                  # incluir el signo que acaba de cerrar
            i = self.cur - 1
            while i > 0 and self.texto[i - 1] not in ".!?\n¿¡" and self.cur - i < 300:
                i -= 1
        frase = self.texto[i:self.cur]
        # reglas de la RAE: siempre, aunque la palabra esté protegida
        cambios = []
        for a, b, n in self.gramatica.revisar(frase, cerrada):
            if frase[a:b].lower() in ("el", "tu", "mi") and n.lower() in ("él", "tú", "mí"):
                sig = PALABRA_RE.search(frase, b)
                if sig and frase[b:sig.start()].strip() == "" and (
                        self.m.es_ingles(sig.group().lower())
                        or not self.m.conocida(sig.group().lower())):
                    continue          # "el gym", "el wallpanel": artículo + palabra extranjera
            sig = PALABRA_RE.search(frase, b)
            if (sig and frase[b:sig.start()].strip() == "" and sig.group().islower()
                    and not self.m.conocida(sig.group()) and not self.m.es_ingles(sig.group())):
                continue              # "esta opocio": la de detrás está mal escrita, esperar
            cambios.append((a, b, n))
        if not cambios:
            return
        nueva = frase
        for a, b, n in sorted(cambios, reverse=True):
            nueva = nueva[:a] + n + nueva[b:]
        primero = cambios[0][0]
        self._regla_rae = True
        try:
            self._reescribir(i + primero, nueva[primero:])
        finally:
            self._regla_rae = False
        self.ultima_corr = None

    def _tildes_pregunta(self):
        """Al cerrar con "?": "como estas?" -> "cómo estás?", "que hora es?" ->
        "qué hora es?". Busca el principio de la pregunta."""
        if self._frase_inglesa():
            return                                   # frase en inglés: reglas del español no
        t, fin = self.texto, self.cur - 1            # fin: posición del "?"
        i = fin
        while i > 0 and t[i - 1] not in ".!?\n¿¡":
            i -= 1
        if i == 0 and not self.inicio_campo:
            return                                   # no sabemos dónde empieza la frase
        import re
        todos = list(re.finditer(r"[^\W\d_]+", t[i:fin]))
        trozos = todos[:9]
        if not trozos:
            return
        # "completa": la última de las 9 es de verdad la última de la frase
        # (si no, "...con zócalo y que se active!" ponía "qué" a media frase)
        nuevas = self.m.tilde_pregunta([m.group() for m in trozos], len(todos) <= 9)
        if all(m.group().lower() == n for m, n in zip(trozos, nuevas)):
            return
        ini = i + trozos[0].start()
        partes, pos = [], ini
        for m, n in zip(trozos, nuevas):
            ia, ib = i + m.start(), i + m.end()
            partes.append(t[pos:ia])
            partes.append(aplicar_mayus(m.group(), n) if m.group().lower() != n else m.group())
            pos = ib
        partes.append(t[pos:self.cur])
        self._regla_rae = True                     # interrogativos con tilde: RAE
        try:
            self._reescribir(ini, "".join(partes))
        finally:
            self._regla_rae = False
        self.ultima_corr = None
        for k, (m, n) in enumerate(zip(trozos, nuevas)):
            if m.group().lower() != n and k + 1 < len(nuevas):
                self.m.cambiar_pareja(m.group(), n, nuevas[k + 1])

    def borrar(self):
        self._tecla()
        with self.lock:
            # tras una corrección, Retroceso borra normal; lo que escribiste
            # queda en la barra por si lo quieres recuperar
            self.espacio_auto = None
            if not self._borr:
                ur = getattr(self, "_ult_reesc", None)
                self._borr = {"antes": self._cola(), "n": 0,
                              "corr": list(self.ultima_corr) if self.ultima_corr else None,
                              # justo después de reescribir hacia atrás: ¿la deshaces?
                              # (las reglas de la RAE no se aprenden a deshacer)
                              "reesc": [ur[0], ur[1]] if ur and not ur[2] else None}
            self._borr["n"] += 1
            if self.ultima_corr:                   # volviste atrás justo tras corregir
                self._d("rechazo", de=self.ultima_corr[0], a=self.ultima_corr[1])
                self.deshacer_ini = self.cur - 1 - len(self.ultima_corr[1])
                self.rechazadas[self.ultima_corr[0].lower()] = self.ultima_corr[1]
                if len(self.rechazadas) > 30:
                    self.rechazadas.pop(next(iter(self.rechazadas)))
            if self.ultima_corr:     # sigue de opción mientras borras la corregida
                self.deshacer, self.ultima_corr = self.ultima_corr, None
            elif (self.cur > 1 and self.texto[self.cur - 1] == " "
                    and self.texto[self.cur - 2].isalpha()):
                # vuelves a una palabra que no se corrigió: la que escribiste queda
                # de primera opción mientras la editas ("Wallpanel" -> "Wallpan")
                i = self.cur - 1
                while i > 0 and self.texto[i - 1].isalpha():
                    i -= 1
                w = self.texto[i:self.cur - 1]
                if len(w) >= 2:
                    self.deshacer, self.deshacer_ini = (w, w), i
            if self.cur > 0:
                self.texto = self.texto[:self.cur - 1] + self.texto[self.cur:]
                self.cur -= 1
            else:
                self.reiniciar_sin_aviso()         # texto que no conocemos
        self.al_cambiar()

    def suprimir(self):
        with self.lock:
            self.ultima_corr = None
            self.opciones_corr = False
            self.espacio_auto = None
            if self.cur < len(self.texto):
                self.texto = self.texto[:self.cur] + self.texto[self.cur + 1:]
            else:
                self.reiniciar_sin_aviso()
        self.al_cambiar()

    def izquierda(self):
        with self.lock:
            self.ultima_corr = None
            self.opciones_corr = False
            self.espacio_auto = None
            if self.cur > 0:
                self.cur -= 1
            else:
                self.reiniciar_sin_aviso()
        self.al_cambiar()

    def derecha(self):
        with self.lock:
            self.ultima_corr = None
            self.opciones_corr = False
            self.espacio_auto = None
            if self.cur < len(self.texto):
                self.cur += 1
            else:
                self.reiniciar_sin_aviso()
        self.al_cambiar()

    def reiniciar(self):
        with self.lock:
            self.reiniciar_sin_aviso()
        self.al_cambiar()

    def elegir(self, i):
        with self.lock:
            if i >= len(self.visibles):
                return False
            if self.opciones_corr and self.ultima_corr:
                # cambiar la palabra recién corregida sin tocar el espacio de detrás
                original, corregida = self.ultima_corr
                self.rechazadas.pop(original.lower(), None)   # ya elegiste en la barra
                sep = self.texto[self.cur - 1]
                ini = self.cur - 1 - len(corregida)
                palabra = aplicar_mayus(original, self.visibles[i])
                self._d("elige", escrito=original, corregida=corregida, palabra=palabra,
                        pos=i, modo="opciones", via=self._via())
                self.salida.reemplazar(len(corregida) + 1, palabra + sep)
                anterior = self._anterior(ini)
                self.texto = self.texto[:ini] + palabra + sep + self.texto[self.cur:]
                self.cur = ini + len(palabra) + 1
                if palabra.lower() == original.lower():
                    self.m.proteger(palabra)      # era lo que querías: no corregirla más
                else:
                    self.m.aprender(palabra, anterior)
                self.ultima_corr = self.deshacer = None
                self.opciones_corr = False
                self.espacio_auto = None
            else:
                return self._elegir_normal(i)
        self.al_cambiar()
        return True

    def _elegir_normal(self, i):
        with self.lock:
            a, b, _ = self._tramo()
            actual = self.texto[a:b]
            palabra = aplicar_mayus(actual, self.visibles[i]) if actual else self.visibles[i]
            sep = "" if self.texto[b:b + 1] == " " else " "
            self._d("elige", escrito=actual, palabra=palabra, pos=i,
                    modo="deshacer" if self.deshacer else "normal",
                    ant=self._anterior(a), via=self._via())
            # borra la palabra entera, también lo que queda a la derecha del cursor
            self.salida.reemplazar(self.cur - a, palabra + sep, b - self.cur)
            anterior = self._anterior(a)
            self.texto = self.texto[:a] + palabra + sep + self.texto[b:]
            self.cur = a + len(palabra) + len(sep)
            self.espacio_auto = self.cur if sep == " " else None   # lo puso el teclado
            if self.deshacer:
                self.rechazadas.pop(self.deshacer[0].lower(), None)   # ya elegiste en la barra
            if (self.deshacer and palabra.lower() == self.deshacer[0].lower()
                    and self.deshacer[0] != self.deshacer[1]):
                self.m.proteger(palabra)          # no volver a corregirla
            else:
                self.m.aprender(palabra, anterior)
                if actual and not self.deshacer:
                    self.m.registrar_eleccion(actual, palabra, anterior)
            self.ultima_corr = self.deshacer = None
            self._cerrar_borrado()
        self.al_cambiar()
        return True

    # ---------- para la barra ----------
    def palabra_actual(self):
        with self.lock:
            a, b, sucia = self._tramo()
            return self.texto[a:b], sucia

    def calcular(self):
        with self.lock:
            self.emoji = None
            self.emoji_completa = False
            palabras = self._calcular_palabras()
            self._medir()
            if self.diario:
                a, b, _ = self._tramo()
                if b == self.cur:
                    if not self._pred or self._pred["a"] != a:
                        self._pred = {"a": a, "h": {}}
                    self._pred["h"].setdefault(self.cur - a, list(self.visibles))
            if self.cfg.get("emojis", True) and not (self.pausado or self.contrasena):
                palabra, a, b = self._palabra_para_emoji()
                self.emoji = self.m.emoji_para(palabra) if palabra else None
                if not self.emoji and palabra and b == self.cur and self.visibles:
                    # "piz" -> la palabra que predice ("pizza") tiene emoji 🍕
                    self.emoji = self.m.emoji_para(self.visibles[0])
                    self.emoji_completa = bool(self.emoji)
            return palabras

    def _calcular_palabras(self):
        with self.lock:
            self.resaltar = False
            a, b, sucia = self._tramo()
            buf = self.texto[a:b]
            if self.pausado or self.contrasena or sucia:
                self.visibles = []
                return []
            if self.opciones_corr and self.ultima_corr:
                original, corregida = self.ultima_corr
                ini = self.cur - 1 - len(corregida)
                self.visibles = self._opciones_de(original, corregida, self._anterior(ini))
                return list(self.visibles)
            anterior = self._anterior(a)
            if self.deshacer and b == self.cur and buf == self.deshacer[1]:
                self.visibles = self._opciones_de(*self.deshacer, anterior)
                return list(self.visibles)
            if (self.deshacer and b == self.cur
                    and a == getattr(self, "deshacer_ini", -1)
                    and any(x.lower().startswith(buf.lower()) for x in self.deshacer)):
                # borraste (parte de) la corregida: lo que tú escribiste sigue de opción
                original = self.deshacer[0]
                n = self.cfg["num_sugerencias"]
                otras = self.m.sugerencias(buf, anterior, n + 1)
                self.visibles = ([original] + [v for v in otras
                                               if v.lower() != original.lower()])[:n]
                return list(self.visibles)
            self.visibles = self.m.sugerencias(buf, anterior, self.cfg["num_sugerencias"])
            self.visibles_para = (self.texto, self.cur)
            if (not buf and self.cfg.get("mayuscula_inicial", True)
                    and self._inicio_frase(self.cur)):
                self.visibles = [v[:1].upper() + v[1:] for v in self.visibles]
            if not buf:
                # ¿pondrá el espacio la siguiente palabra? solo si la sueles escribir aquí
                self.resaltar = bool(
                    self.visibles and self.cfg.get("espacio_predice", True)
                    and self.cur > 0 and self.texto[self.cur - 1] == " "
                    and self.m.veces_siguiente(anterior, self.visibles[0])
                    >= self.cfg.get("veces_para_predecir", 2))
                return list(self.visibles)
            self.deshacer = None
            # ¿la primera es la que pondrá el espacio? (solo al final de la palabra)
            self.resaltar = False
            if (buf and b == self.cur and self.cfg["autocorregir"]
                    and len(buf) >= self.cfg["min_letras_autocorregir"]):
                r = self.m.reemplazo(buf, anterior)
                self.ultimo_reemplazo = ((buf, anterior), r)   # para el Enter
                self.resaltar = bool(r)
            elif (buf and b == self.cur and self.cfg["autocorregir"]
                    and self.cfg.get("completar_corta", True)):
                c = self.m.completar_corta(buf, anterior)
                if c:                                  # "qu" -> que: el espacio ya completa
                    c = aplicar_mayus(buf, c)
                    self.visibles = [c] + [v for v in self.visibles if v.lower() != c.lower()]
                    self.visibles = self.visibles[:self.cfg["num_sugerencias"]]
                    self.resaltar = True
            return list(self.visibles)
