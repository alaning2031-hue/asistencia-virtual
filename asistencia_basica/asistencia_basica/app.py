"""Sistema de Asistencia Virtual - Universidad de Pamplona.

Para encenderlo:   py app.py     y abrir  http://127.0.0.1:8000

RESPONSABLES POR MÓDULO (según el cronograma del proyecto, EDT 1.3):
  1.3.1 Autenticación ............... Donny Javier López
  1.3.2 Proyección Docente (TOTP) ... Donny Javier López
  1.3.3 Registro Estudiantil ........ Andy Gabriel Rivera Calderón
  1.3.4 Reportes .................... Andy Gabriel Rivera Calderón
  1.3.5 Seguimiento ................. Andy Gabriel Rivera Calderón
  1.3.6 Contingencia ................ Alan Yesid Beltrán
  1.3.7 Seguridad y Optimización .... Donny Javier López
  1.2.1 Arquitectura ............... Marialis Savet Morante Villamizar
  1.2.2 UI Mobile-First / 1.2.3 Vistas del docente ... Alan Yesid Beltrán
  1.4 Pruebas: 1.4.1 y 1.4.2 Marialis Savet Morante Villamizar; 1.4.3 Donny Javier López
Los responsables revisan, prueban y sustentan su módulo. Declaración de uso de IA: ver LEEME.txt.
"""
import csv
import io
import math
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from functools import wraps

import segno
from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from flask_compress import Compress
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import basedatos as bd
import reporte_excel
import totp
from basedatos import buscar, buscar_uno, ejecutar
from configuracion import (BLOQUEO_SEGUNDOS, DESFASE_HORAS, DOMINIO, DURACIONES,
                           DURACION_POR_DEFECTO, MAX_INTENTOS, METODO_CLAVE, MINUTOS_LIMITE_CODIGO,
                           MINUTOS_TARDE, HORAS_FALLA_TARDE, HORAS_CLASE_DEFECTO,
                           LIMITE_HORAS_DEFECTO, ROLES, GRACIA_SEGUNDOS, HORAS_CIERRE_AUTOMATICO)



def clave_secreta():
    """La clave secreta firma las cookies de sesión. Debe ser SIEMPRE la misma:
    si cambia (por ejemplo al reiniciar el servidor), todos pierden la sesión.
    Se toma de la variable SECRET_KEY o, si no existe, de un archivo que se crea una sola vez."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    ruta = os.path.join(os.path.dirname(os.path.abspath(bd.RUTA)), "clave_secreta.txt")
    if not os.path.exists(ruta):
        with open(ruta, "w") as archivo:
            archivo.write(secrets.token_hex(32))
    with open(ruta) as archivo:
        return archivo.read().strip()


app = Flask(__name__)
app.secret_key = clave_secreta()
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True
# Con https (en el hosting) la cookie de sesión solo viaja cifrada
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("PUBLIC_URL", "").startswith("https://")
# En el hosting la página pasa por un proxy: así Flask sabe que la dirección real es https://
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
Compress(app)                      # comprime las respuestas (RNF04: ahorrar datos móviles)
app.teardown_appcontext(bd.cerrar)  # cierra la base de datos al terminar cada petición
bd.crear_tablas()


# ======================================================================
#  Funciones de apoyo
#  Seguridad transversal (CSRF, claves): módulo 1.3.7 - Donny Javier López
#  Interfaz y plantillas (templates/, static/): módulo 1.2.2 - Alan Yesid Beltrán
# ======================================================================
def hora_local(instante):
    """Convierte un instante (segundos) a la hora de Colombia."""
    return datetime.fromtimestamp(instante, tz=timezone.utc) + timedelta(hours=DESFASE_HORAS)


@app.template_filter("fecha")
def filtro_fecha(instante):
    return hora_local(instante).strftime("%d/%m/%Y")


@app.template_filter("hora")
def filtro_hora(instante):
    return hora_local(instante).strftime("%H:%M")


@app.template_filter("horas")
def filtro_horas(valor):
    """Muestra 4.0 como 4 y 1.5 como 1.5"""
    valor = float(valor or 0)
    return str(int(valor)) if valor == int(valor) else str(valor)


def dominio_valido(correo):
    """RF01: correo bien escrito (sin espacios ni símbolos raros) y del dominio institucional."""
    return re.fullmatch(r"[a-z0-9._%+-]+@" + re.escape(DOMINIO), correo) is not None


@app.context_processor
def utilidades_de_plantillas():
    def csrf():
        # Código secreto que viaja en cada formulario para evitar envíos falsos desde otras páginas
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]
    return {"csrf": csrf}


@app.before_request
def revisar_formularios():
    if request.method == "POST":
        enviado = request.form.get("csrf", "")
        if not enviado or not secrets.compare_digest(enviado, session.get("csrf", "")):
            # Pasa si la página llevaba mucho tiempo abierta o se abrió antes de reiniciar el servidor
            flash("La página había expirado. Inténtalo de nuevo.", "error")
            volver = request.referrer or ""
            if not volver.startswith(request.host_url):   # solo se vuelve a páginas de este mismo sitio
                volver = url_for("login")
            return redirect(volver)
    cerrar_clases_olvidadas()


_ultima_revision = [0.0]


def cerrar_clases_olvidadas():
    """Si el docente olvidó cerrar una clase, se cierra sola cuando pasan (horas de la clase + 1) horas.
    Se revisa como máximo una vez por minuto para no recargar la base de datos."""
    ahora = time.time()
    if ahora - _ultima_revision[0] < 60:
        return
    _ultima_revision[0] = ahora
    vencidas = buscar("""SELECT s.id, s.inicio, m.horas_clase FROM sesiones s JOIN materias m ON m.id = s.materia_id
                         WHERE s.activa = 1 AND s.inicio + (m.horas_clase + ?) * 3600 < ?""",
                      (HORAS_CIERRE_AUTOMATICO, ahora))
    for clase in vencidas:
        ejecutar("UPDATE sesiones SET activa=0, cierre=? WHERE id=?",
                 (clase["inicio"] + (clase["horas_clase"] + HORAS_CIERRE_AUTOMATICO) * 3600, clase["id"]))


@app.errorhandler(403)
def prohibido(error):
    return render_template("error.html", titulo="Acceso no permitido",
                           texto="Tu usuario no tiene permiso para ver esta página."), 403


@app.errorhandler(404)
def no_encontrado(error):
    return render_template("error.html", titulo="Página no encontrada",
                           texto="La dirección no existe o no tienes acceso a ella."), 404


@app.errorhandler(500)
def error_interno(error):
    return render_template("error.html", titulo="Ocurrió un error",
                           texto="Inténtalo de nuevo en unos segundos. Si continúa, avisa al administrador."), 500


def usuario_actual():
    """Devuelve el usuario con sesión válida, o None."""
    uid = session.get("uid")
    if uid is None:
        return None
    usuario = buscar_uno("SELECT * FROM usuarios WHERE id=?", (uid,))
    # RNF03: si el token guardado es distinto, el usuario inició sesión en otro dispositivo
    if usuario is None or not usuario["activo"] or usuario["token_sesion"] != session.get("token"):
        session.clear()
        flash("Tu sesión se cerró (iniciaste sesión en otro dispositivo o expiró).", "error")
        return None
    return usuario


def requiere(*roles):
    """Protege una página: solo entra quien tenga sesión y uno de los roles indicados."""
    def decorador(funcion):
        @wraps(funcion)
        def interior(*args, **kwargs):
            usuario = usuario_actual()
            if usuario is None:
                return redirect(url_for("login"))
            if usuario["debe_cambiar"] and request.endpoint != "cambiar_clave":
                return redirect(url_for("cambiar_clave"))   # clave temporal: debe cambiarla
            g.usuario = usuario                               # para mostrar su nombre en la cabecera
            if roles and usuario["rol"] not in roles:
                abort(403)
            return funcion(*args, **kwargs)
        return interior
    return decorador


def pagina_de_inicio(usuario):
    return url_for({"estudiante": "inicio_estudiante", "docente": "inicio_docente",
                    "admin": "inicio_admin"}[usuario["rol"]])


def hashear(clave):
    return generate_password_hash(clave, method=METODO_CLAVE)


def clave_valida(clave):
    """Mínimo 8 caracteres, con letras y números."""
    return len(clave) >= 8 and any(c.isalpha() for c in clave) and any(c.isdigit() for c in clave)


def clave_temporal():
    letras = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(letras) for _ in range(10))


# ======================================================================
#  Inicio de sesión (RF01, RNF03, módulo 1.3.7)
#  Módulo 1.3.1 Autenticación - Responsable (según el cronograma): Donny Javier López
#  Bloqueo por intentos y sesión única: módulo 1.3.7 - Donny Javier López
# ======================================================================
@app.route("/", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        usuario = usuario_actual()
        if usuario is not None:
            return redirect(pagina_de_inicio(usuario))
        return render_template("login.html")

    correo = request.form.get("correo", "").strip().lower()
    clave = request.form.get("clave", "")

    # RF01: solo correos del dominio institucional
    if not dominio_valido(correo):
        flash(f"Acceso denegado: solo se permiten correos @{DOMINIO}", "error")
        return render_template("login.html"), 403

    # Bloqueo: demasiados intentos fallidos en los últimos 5 minutos
    desde = time.time() - BLOQUEO_SEGUNDOS
    fallos = buscar_uno("SELECT COUNT(*) AS n FROM intentos WHERE correo=? AND momento>?",
                        (correo, desde))["n"]
    if fallos >= MAX_INTENTOS:
        flash("Demasiados intentos fallidos. Espera 5 minutos e inténtalo de nuevo.", "error")
        return render_template("login.html"), 429

    usuario = buscar_uno("SELECT * FROM usuarios WHERE correo=?", (correo,))
    if usuario is None or not check_password_hash(usuario["clave_hash"], clave):
        ejecutar("INSERT INTO intentos (correo, momento) VALUES (?, ?)", (correo, time.time()))
        ejecutar("DELETE FROM intentos WHERE momento<?", (time.time() - 3600,))   # limpieza
        flash("Correo o contraseña incorrectos", "error")
        return render_template("login.html"), 401
    if not usuario["activo"]:
        flash("Tu cuenta está desactivada. Comunícate con el administrador.", "error")
        return render_template("login.html"), 403

    ejecutar("DELETE FROM intentos WHERE correo=?", (correo,))
    # RNF03: guardar un token nuevo cierra cualquier sesión anterior de este usuario
    token = secrets.token_hex(16)
    ejecutar("UPDATE usuarios SET token_sesion=? WHERE id=?", (token, usuario["id"]))
    session.clear()
    session["uid"] = usuario["id"]
    session["token"] = token
    return redirect(pagina_de_inicio(usuario))


@app.post("/salir")
def salir():
    uid = session.get("uid")
    if uid is not None:
        ejecutar("UPDATE usuarios SET token_sesion=NULL WHERE id=?", (uid,))
    session.clear()
    return redirect(url_for("login"))


@app.route("/clave", methods=["GET", "POST"])
@requiere()
def cambiar_clave():
    usuario = g.usuario
    if request.method == "POST":
        actual = request.form.get("actual", "")
        nueva = request.form.get("nueva", "")
        if not check_password_hash(usuario["clave_hash"], actual):
            flash("La contraseña actual no es correcta.", "error")
        elif nueva != request.form.get("repetir", ""):
            flash("Las contraseñas nuevas no coinciden.", "error")
        elif nueva == actual:
            flash("La contraseña nueva debe ser distinta de la actual.", "error")
        elif not clave_valida(nueva):
            flash("La contraseña nueva debe tener mínimo 8 caracteres, con letras y números.", "error")
        else:
            token = secrets.token_hex(16)    # cierra las demás sesiones
            ejecutar("UPDATE usuarios SET clave_hash=?, debe_cambiar=0, token_sesion=? WHERE id=?",
                     (hashear(nueva), token, usuario["id"]))
            session["token"] = token
            flash("Contraseña actualizada.", "ok")
            return redirect(pagina_de_inicio(usuario))
    return render_template("cambiar_clave.html", obligatorio=bool(usuario["debe_cambiar"]))


@app.route("/qr.svg")
def codigo_qr():
    """QR que lleva al inicio de sesión (así los estudiantes no escriben el enlace)."""
    direccion = os.environ.get("PUBLIC_URL") or request.host_url
    imagen = io.BytesIO()
    segno.make(direccion, error="m").save(imagen, kind="svg", scale=8, border=2, dark="#1f3a8a")
    return Response(imagen.getvalue(), mimetype="image/svg+xml",
                    headers={"Cache-Control": "no-store"})


# ======================================================================
#  ESTUDIANTE  (RF03, RF05)
#  Registro (1.3.3): Andy Gabriel Rivera Calderón | Seguimiento (1.3.5): Andy Gabriel Rivera Calderón
# ======================================================================
def horas_de_falla(materia, clases_cerradas, asistencias):
    """Horas de falla = clases sin asistir x horas de la clase + horas de falla de las clases a las que llegó tarde.
    `asistencias` es la lista de filas (horas_falla) de las clases cerradas en las que sí hubo registro."""
    ausentes = clases_cerradas - len(asistencias)
    return ausentes * materia["horas_clase"] + sum(asistencias)


def estado_por_horas(materia, horas):
    """Pierde la materia al llegar al límite de horas de falla (RF05)."""
    if horas >= materia["limite"]:
        return "perdida"
    if horas + materia["horas_clase"] >= materia["limite"]:
        return "riesgo"           # una ausencia más y la pierde
    return "normal"


def seguimiento(estudiante_id):
    """Por cada materia: clases, asistencias y horas de falla frente al límite (RF05)."""
    # Módulo 1.3.5 Seguimiento - Responsable (según el cronograma): Andy Gabriel Rivera Calderón
    materias = buscar("""SELECT m.*, u.nombre AS docente, i.desde FROM materias m
                         JOIN inscripciones i ON i.materia_id = m.id
                         JOIN usuarios u ON u.id = m.docente_id
                         WHERE i.estudiante_id = ? ORDER BY m.nombre""", (estudiante_id,))
    resultado = []
    for m in materias:
        # Solo cuentan las clases cerradas que terminaron después de que lo inscribieran
        clases = buscar_uno("SELECT COUNT(*) AS n FROM sesiones WHERE materia_id=? AND activa=0 AND cierre>=?",
                            (m["id"], m["desde"]))["n"]
        registros = buscar("""SELECT a.horas_falla, a.estado FROM asistencias a
                              JOIN sesiones s ON s.id = a.sesion_id
                              WHERE s.materia_id=? AND s.activa=0 AND s.cierre>=? AND a.estudiante_id=?""",
                           (m["id"], m["desde"], estudiante_id))
        horas = horas_de_falla(m, clases, [r["horas_falla"] for r in registros])
        en_curso = buscar_uno("SELECT id FROM sesiones WHERE materia_id=? AND activa=1", (m["id"],))
        registrado = en_curso is not None and buscar_uno(
            "SELECT 1 FROM asistencias WHERE sesion_id=? AND estudiante_id=?", (en_curso["id"], estudiante_id)) is not None
        fila = dict(m)
        fila.update(clases=clases, asistidas=len(registros),
                    tardes=sum(1 for r in registros if r["estado"] == "tarde"),
                    ausentes=clases - len(registros), horas_falla=horas,
                    estado=estado_por_horas(m, horas), en_curso=en_curso is not None, registrado=registrado,
                    porcentaje_horas=min(100, round(100 * horas / m["limite"])))
        resultado.append(fila)
    return resultado


@app.get("/estudiante")
@requiere("estudiante")
def inicio_estudiante():
    materias = seguimiento(g.usuario["id"])
    en_riesgo = sum(1 for m in materias if m["estado"] != "normal")
    en_curso = sum(1 for m in materias if m["en_curso"])
    return render_template("estudiante.html", materias=materias, en_riesgo=en_riesgo, en_curso=en_curso)


@app.post("/estudiante/registrar")
@requiere("estudiante")
def registrar_asistencia():
    """RF03: se registra solo si el código coincide con el vigente en este instante."""
    # Se quitan espacios y guiones por si el estudiante escribió "ABC 123" o "ABC-123"
    codigo = re.sub(r"[\s-]", "", request.form.get("codigo", "")).upper()
    if not totp.formato_valido(codigo):
        flash("El código debe tener 6 caracteres (letras y números).", "error")
        return redirect(url_for("inicio_estudiante"))

    # Clases activas de las materias en las que el estudiante está inscrito
    activas = buscar("""SELECT s.*, m.nombre AS materia FROM sesiones s
                        JOIN materias m ON m.id = s.materia_id
                        JOIN inscripciones i ON i.materia_id = s.materia_id
                        WHERE s.activa = 1 AND i.estudiante_id = ?""", (g.usuario["id"],))
    ahora = time.time()
    for clase in activas:
        if totp.verificar(clase["secreto"], clase["intervalo"], codigo, GRACIA_SEGUNDOS):
            minutos = (ahora - clase["inicio"]) / 60
            if minutos > MINUTOS_LIMITE_CODIGO:
                flash(f"Pasaron más de {MINUTOS_LIMITE_CODIGO} minutos desde el inicio de la clase: "
                      "el código ya no se acepta. Pide al docente que te marque la asistencia.", "error")
                return redirect(url_for("inicio_estudiante"))
            estado = "tarde" if minutos > MINUTOS_TARDE else "puntual"
            # INSERT OR IGNORE: si ya estaba registrado, no se duplica
            cursor = ejecutar("""INSERT OR IGNORE INTO asistencias
                                 (sesion_id, estudiante_id, registro, metodo, estado, horas_falla)
                                 VALUES (?,?,?,'codigo',?,?)""",
                              (clase["id"], g.usuario["id"], ahora, estado,
                               HORAS_FALLA_TARDE if estado == "tarde" else 0))
            if cursor.rowcount == 0:
                flash(f"Ya tenías la asistencia registrada en {clase['materia']}.", "ok")
            elif estado == "tarde":
                flash(f"Asistencia registrada en {clase['materia']} como TARDE "
                      f"(llegaste después de {MINUTOS_TARDE} minutos): se te cuenta {HORAS_FALLA_TARDE} hora(s) de falla.", "ok")
            else:
                flash(f"Asistencia exitosa en {clase['materia']}.", "ok")
            return redirect(url_for("inicio_estudiante"))
    # ¿El código es de una clase de otra materia en la que no está inscrito? Se le avisa claramente.
    for clase in buscar("""SELECT s.secreto, s.intervalo, m.nombre, m.grupo FROM sesiones s
                           JOIN materias m ON m.id = s.materia_id WHERE s.activa = 1"""):
        if totp.verificar(clase["secreto"], clase["intervalo"], codigo, GRACIA_SEGUNDOS):
            flash(f"Ese código es de {clase['nombre']} (grupo {clase['grupo']}) y no estás inscrito en esa materia. "
                  "Si es un error, comunícate con el administrador.", "error")
            return redirect(url_for("inicio_estudiante"))
    flash("Código inválido o vencido. Escribe el código que se ve AHORA en la pantalla del docente.", "error")
    return redirect(url_for("inicio_estudiante"))


@app.get("/estudiante/materia/<int:materia_id>")
@requiere("estudiante")
def historial_estudiante(materia_id):
    materia = next((m for m in seguimiento(g.usuario["id"]) if m["id"] == materia_id), None)
    if materia is None:
        abort(404)
    clases = buscar("""SELECT s.inicio, a.metodo, a.estado, a.horas_falla FROM sesiones s
                       LEFT JOIN asistencias a ON a.sesion_id = s.id AND a.estudiante_id = ?
                       WHERE s.materia_id = ? AND s.activa = 0 AND s.cierre >= ? ORDER BY s.inicio DESC""",
                    (g.usuario["id"], materia_id, materia["desde"]))
    return render_template("historial_estudiante.html", materia=materia, clases=clases)


# ======================================================================
#  DOCENTE  (RF02, RF04, RF06)
#  Proyección y código (1.3.2): Donny Javier López | Reportes (1.3.4): Andy Gabriel Rivera Calderón
#  Marcado manual (1.3.6 Contingencia): Alan Yesid Beltrán | Vistas del docente (1.2.3): Alan Yesid Beltrán
# ======================================================================
def materia_del_docente(materia_id):
    materia = buscar_uno("SELECT * FROM materias WHERE id=? AND docente_id=?",
                         (materia_id, g.usuario["id"]))
    if materia is None:
        abort(404)
    return materia


def clase_del_docente(sesion_id):
    clase = buscar_uno("""SELECT s.*, m.nombre AS materia, m.grupo, m.codigo AS codigo_materia,
                          m.docente_id, m.horas_clase FROM sesiones s JOIN materias m ON m.id = s.materia_id
                          WHERE s.id = ?""", (sesion_id,))
    if clase is None or clase["docente_id"] != g.usuario["id"]:
        abort(404)
    return clase


# Condición SQL: el estudiante (inscripción i) ya estaba inscrito en la clase s
# (la clase sigue abierta o terminó después de que lo inscribieran)
INSCRITO_EN_LA_CLASE = "(s.cierre IS NULL OR s.cierre >= i.desde)"


def lista_de_la_clase(clase):
    """Estudiantes inscritos en esta clase y si están presentes."""
    return buscar(f"""SELECT u.id, u.codigo, u.nombre, a.metodo, a.estado, a.horas_falla FROM inscripciones i
                      JOIN sesiones s ON s.id = ? AND s.materia_id = i.materia_id
                      JOIN usuarios u ON u.id = i.estudiante_id
                      LEFT JOIN asistencias a ON a.estudiante_id = u.id AND a.sesion_id = s.id
                      WHERE {INSCRITO_EN_LA_CLASE} ORDER BY u.nombre""", (clase["id"],))


def contar_presentes(sesion_id):
    """Cuántos estudiantes inscritos tienen asistencia en la clase (no cuenta a los que ya quitaron)."""
    return buscar_uno(f"""SELECT COUNT(*) AS n FROM asistencias a
                          JOIN sesiones s ON s.id = a.sesion_id
                          JOIN inscripciones i ON i.estudiante_id = a.estudiante_id AND i.materia_id = s.materia_id
                          WHERE a.sesion_id = ? AND {INSCRITO_EN_LA_CLASE}""", (sesion_id,))["n"]


@app.get("/docente")
@requiere("docente")
def inicio_docente():
    filas = buscar("""SELECT m.*, (SELECT id FROM sesiones WHERE materia_id = m.id AND activa = 1)
                         AS clase_activa FROM materias m WHERE m.docente_id = ?
                         ORDER BY m.nombre, m.grupo""", (g.usuario["id"],))
    materias = []
    for m in filas:
        cerradas = buscar_uno("SELECT COUNT(*) AS n FROM sesiones WHERE materia_id=? AND activa=0", (m["id"],))["n"]
        resumen = resumen_materia(m)
        inscritos = len(resumen)
        posibles = sum(r["clases"] for r in resumen)          # clases que le correspondían a cada estudiante
        promedio = round(100 * sum(r["asistidas"] for r in resumen) / posibles) if posibles else None
        en_riesgo = sum(1 for r in resumen if r["estado"] != "normal")
        materias.append(dict(m, clases=cerradas, inscritos=inscritos, promedio=promedio, en_riesgo=en_riesgo))
    return render_template("docente.html", materias=materias, duraciones=DURACIONES,
                           por_defecto=DURACION_POR_DEFECTO,
                           total_clases=sum(m["clases"] for m in materias),
                           total_riesgo=sum(m["en_riesgo"] for m in materias),
                           activas=sum(1 for m in materias if m["clase_activa"]))


@app.post("/docente/iniciar")
@requiere("docente")
def iniciar_clase():
    materia = materia_del_docente(request.form.get("materia_id", type=int))
    activa = buscar_uno("SELECT id FROM sesiones WHERE materia_id=? AND activa=1", (materia["id"],))
    if activa is not None:                      # ya había una clase en curso: se retoma
        return redirect(url_for("ver_clase", sesion_id=activa["id"]))
    intervalo = request.form.get("intervalo", DURACION_POR_DEFECTO, type=int)
    if intervalo not in DURACIONES:
        intervalo = DURACION_POR_DEFECTO
    try:
        cursor = ejecutar("INSERT INTO sesiones (materia_id, inicio, secreto, intervalo) VALUES (?,?,?,?)",
                          (materia["id"], time.time(), secrets.token_hex(16), intervalo))
    except sqlite3.IntegrityError:              # doble clic: la otra petición ya creó la clase
        bd.abrir().rollback()
        activa = buscar_uno("SELECT id FROM sesiones WHERE materia_id=? AND activa=1", (materia["id"],))
        return redirect(url_for("ver_clase", sesion_id=activa["id"]))
    return redirect(url_for("ver_clase", sesion_id=cursor.lastrowid))


@app.get("/docente/clase/<int:sesion_id>")
@requiere("docente")
def ver_clase(sesion_id):
    """Lista de la clase. NO se recarga sola para no borrar lo que el docente está escribiendo;
    el código se muestra en un recuadro aparte (codigo_de_la_clase) que sí se recarga cada 2 s."""
    clase = clase_del_docente(sesion_id)
    estudiantes = lista_de_la_clase(clase)
    presentes = sum(1 for e in estudiantes if e["metodo"])
    return render_template("clase.html", clase=clase, estudiantes=estudiantes, presentes=presentes)


@app.get("/docente/clase/<int:sesion_id>/codigo")
@requiere("docente")
def codigo_de_la_clase(sesion_id):
    """Recuadro pequeño con el código vigente; se recarga solo cada 2 segundos."""
    # Módulo 1.3.2 - Responsable (según el cronograma): Donny Javier López
    clase = clase_del_docente(sesion_id)
    if not clase["activa"]:
        return render_template("codigo_clase.html", clase=clase)
    presentes = contar_presentes(sesion_id)
    total = buscar_uno("SELECT COUNT(*) AS n FROM inscripciones WHERE materia_id=?", (clase["materia_id"],))["n"]
    minutos = int((time.time() - clase["inicio"]) / 60)
    # Momento de la clase: puntual, tarde o código vencido (solo marcado manual)
    if minutos >= MINUTOS_LIMITE_CODIGO:
        fase = "vencido"
    elif minutos >= MINUTOS_TARDE:
        fase = "tarde"
    else:
        fase = "puntual"
    return render_template("codigo_clase.html", clase=clase,
                           codigo=totp.codigo_actual(clase["secreto"], clase["intervalo"]),
                           restante=totp.segundos_restantes(clase["intervalo"]),
                           minutos=minutos, fase=fase,
                           presentes=presentes, total=total,
                           tarde=MINUTOS_TARDE, limite=MINUTOS_LIMITE_CODIGO)


@app.get("/docente/proyeccion/<int:sesion_id>")
@requiere("docente")
def proyeccion(sesion_id):
    """Pantalla grande para proyectar el código en el tablero (RF02)."""
    # Módulo 1.3.2 - Responsable (según el cronograma): Donny Javier López
    clase = clase_del_docente(sesion_id)
    if not clase["activa"]:
        return redirect(url_for("ver_clase", sesion_id=sesion_id))
    return render_template("proyeccion.html", clase=clase,
                           codigo=totp.codigo_actual(clase["secreto"], clase["intervalo"]),
                           restante=totp.segundos_restantes(clase["intervalo"]),
                           presentes=contar_presentes(sesion_id),
                           total=buscar_uno("SELECT COUNT(*) AS n FROM inscripciones WHERE materia_id=?",
                                            (clase["materia_id"],))["n"])


@app.post("/docente/clase/<int:sesion_id>/manual")
@requiere("docente")
def registro_manual(sesion_id):
    """RF06: el docente marca o quita la asistencia a mano (sin internet o falla del celular)."""
    # Módulo 1.3.6 Contingencia - Responsable (según el cronograma): Alan Yesid Beltrán
    clase = clase_del_docente(sesion_id)
    estudiante_id = request.form.get("estudiante_id", type=int)
    inscrito = buscar_uno(f"""SELECT 1 FROM inscripciones i JOIN sesiones s ON s.id = ? AND s.materia_id = i.materia_id
                               WHERE i.estudiante_id = ? AND {INSCRITO_EN_LA_CLASE}""", (sesion_id, estudiante_id))
    if inscrito is None:
        abort(404)
    if request.form.get("presente") not in ("0", "1"):
        abort(400)
    if request.form.get("presente") == "1":
        # El docente indica cuántas horas de la clase NO asistió (0 = llegó a tiempo).
        horas = request.form.get("horas_falla", 0, type=float)
        if not math.isfinite(horas):             # "nan" o "inf" no son números válidos
            horas = 0.0
        # Entre 0 y las horas que dura la clase, redondeado a medias horas (0, 0.5, 1, 1.5 ...)
        horas = max(0.0, min(horas, float(clase["horas_clase"])))
        horas = round(horas * 2) / 2
        ejecutar("""INSERT INTO asistencias (sesion_id, estudiante_id, registro, metodo, estado, horas_falla)
                    VALUES (?,?,?,'manual',?,?)
                    ON CONFLICT(sesion_id, estudiante_id)
                    DO UPDATE SET metodo='manual', estado=excluded.estado, horas_falla=excluded.horas_falla""",
                 (sesion_id, estudiante_id, time.time(), "tarde" if horas > 0 else "puntual", horas))
    else:
        ejecutar("DELETE FROM asistencias WHERE sesion_id=? AND estudiante_id=?",
                 (sesion_id, estudiante_id))
    # El ancla (#e123) deja la página en la fila del estudiante y no arriba del todo
    return redirect(url_for("ver_clase", sesion_id=sesion_id) + f"#e{estudiante_id}")


@app.post("/docente/clase/<int:sesion_id>/cerrar")
@requiere("docente")
def cerrar_clase(sesion_id):
    clase = clase_del_docente(sesion_id)
    if clase["activa"]:
        ejecutar("UPDATE sesiones SET activa=0, cierre=? WHERE id=?", (time.time(), sesion_id))
        flash("Clase cerrada. Ya puedes descargar el reporte.", "ok")
    return redirect(url_for("clases_de_la_materia", materia_id=clase["materia_id"]))


def resumen_materia(materia):
    """Por cada estudiante inscrito: clases que le cuentan, asistencias, horas de falla y estado."""
    cerradas = buscar("SELECT id, cierre FROM sesiones WHERE materia_id=? AND activa=0", (materia["id"],))
    horas_por_registro = {(r["sesion_id"], r["estudiante_id"]): r["horas_falla"] for r in buscar(
        """SELECT a.sesion_id, a.estudiante_id, a.horas_falla FROM asistencias a
           JOIN sesiones s ON s.id = a.sesion_id WHERE s.materia_id=? AND s.activa=0""", (materia["id"],))}
    resumen = []
    for e in buscar("""SELECT u.id, u.codigo, u.nombre, u.correo, i.desde FROM usuarios u
                       JOIN inscripciones i ON i.estudiante_id = u.id
                       WHERE i.materia_id=? ORDER BY u.nombre""", (materia["id"],)):
        suyas = [c["id"] for c in cerradas if c["cierre"] is None or c["cierre"] >= e["desde"]]    # clases que le cuentan
        registros = [horas_por_registro[(c, e["id"])] for c in suyas if (c, e["id"]) in horas_por_registro]
        horas = horas_de_falla(materia, len(suyas), registros)
        resumen.append(dict(e, clases=len(suyas), asistidas=len(registros), horas_falla=horas,
                            estado=estado_por_horas(materia, horas)))
    return resumen


@app.get("/docente/materia/<int:materia_id>/clases")
@requiere("docente")
def clases_de_la_materia(materia_id):
    materia = materia_del_docente(materia_id)
    clases = buscar(f"""SELECT s.*,
                           (SELECT COUNT(*) FROM asistencias a JOIN inscripciones i
                              ON i.estudiante_id = a.estudiante_id AND i.materia_id = s.materia_id
                            WHERE a.sesion_id = s.id AND {INSCRITO_EN_LA_CLASE}) AS presentes,
                           (SELECT COUNT(*) FROM inscripciones i
                            WHERE i.materia_id = s.materia_id AND {INSCRITO_EN_LA_CLASE}) AS total
                        FROM sesiones s WHERE s.materia_id = ? ORDER BY s.inicio DESC""", (materia_id,))
    resumen = resumen_materia(materia)
    return render_template("clases_materia.html", materia=materia, clases=clases, resumen=resumen)


@app.get("/docente/materia/<int:materia_id>/reporte.<formato>")
@requiere("docente")
def reporte(materia_id, formato):
    """RF04: consolidado de asistencia en Excel o CSV (solo clases cerradas)."""
    # Módulo 1.3.4 Reportes - Responsable (según el cronograma): Andy Gabriel Rivera Calderón
    if formato not in ("xlsx", "csv"):
        abort(404)
    materia = materia_del_docente(materia_id)
    clases = buscar("SELECT * FROM sesiones WHERE materia_id=? AND activa=0 ORDER BY inicio", (materia_id,))
    # (clase, estudiante) -> "puntual" o "tarde"; si no está, el estudiante faltó
    estados = {(a["sesion_id"], a["estudiante_id"]): a["estado"] for a in buscar(
        """SELECT a.sesion_id, a.estudiante_id, a.estado FROM asistencias a
           JOIN sesiones s ON s.id = a.sesion_id WHERE s.materia_id = ? AND s.activa = 0""", (materia_id,))}
    textos_estado = {"perdida": "PIERDE POR INASISTENCIA", "riesgo": "En riesgo", "normal": "Normal"}

    tabla = [["Código", "Nombre", "Correo"]
             + [f"Clase {n} ({hora_local(c['inicio']).strftime('%d/%m %H:%M')})" for n, c in enumerate(clases, 1)]
             + ["Asistencias", "Tardanzas", "Inasistencias", "% Asistencia", "Horas de falla", "Límite (horas)", "Estado"]]
    for e in resumen_materia(materia):             # ya trae horas de falla y estado de cada estudiante
        fila = [e["codigo"], e["nombre"], e["correo"]]
        asistio = tardes = 0
        for c in clases:
            estado = estados.get((c["id"], e["id"]))
            if c["cierre"] is not None and c["cierre"] < e["desde"]:
                fila.append("No inscrito")         # la clase fue antes de que lo inscribieran
            elif estado is None:
                fila.append("Ausente")
            elif estado == "tarde":
                asistio += 1
                tardes += 1
                fila.append("Tarde")
            else:
                asistio += 1
                fila.append("Presente")
        porcentaje = round(100 * asistio / e["clases"], 1) if e["clases"] else 0.0
        tabla.append(fila + [asistio, tardes, e["clases"] - asistio, porcentaje, e["horas_falla"],
                             materia["limite"], textos_estado[e["estado"]]])

    # Nombre del archivo solo con letras, números y guiones (las tildes o espacios dañan la descarga)
    nombre = re.sub(r"[^A-Za-z0-9_-]", "_", f"asistencia_{materia['codigo']}_{materia['grupo']}")
    if formato == "csv":
        salida = io.StringIO()
        # Un texto que empieza por = + - @ Excel lo tomaría como fórmula: se le antepone un apóstrofo
        segura = [[f"'{v}" if isinstance(v, str) and v[:1] in "=+-@" else v for v in fila] for fila in tabla]
        csv.writer(salida).writerows(segura)
        contenido = salida.getvalue().encode("utf-8-sig")        # utf-8-sig: Excel muestra bien las tildes
        tipo = "text/csv"
    else:
        docente = buscar_uno("SELECT nombre FROM usuarios WHERE id=?", (materia["docente_id"],))["nombre"]
        generado = hora_local(time.time()).strftime("%d/%m/%Y %H:%M")
        contenido = reporte_excel.crear_excel(materia, docente, clases, tabla, generado, hora_local)
        tipo = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(contenido, mimetype=tipo,
                    headers={"Content-Disposition": f'attachment; filename="{nombre}.{formato}"'})


# ======================================================================
#  ADMINISTRADOR  (usuarios, materias e inscripciones)
#  Esta parte no aparece como módulo propio en el cronograma: el equipo debe indicar quién la responde.
# ======================================================================
@app.get("/admin")
@requiere("admin")
def inicio_admin():
    q = request.args.get("q", "").strip()
    rol = request.args.get("rol", "")
    sql, datos = "SELECT * FROM usuarios WHERE 1=1", []
    if rol in ROLES:
        sql += " AND rol = ?"
        datos.append(rol)
    if q:
        sql += " AND (nombre LIKE ? OR correo LIKE ? OR codigo LIKE ?)"
        datos += [f"%{q}%"] * 3
    usuarios = buscar(sql + " ORDER BY rol, nombre LIMIT 100", datos)
    total = buscar_uno(sql.replace("SELECT *", "SELECT COUNT(*) AS n"), datos)["n"]
    return render_template("admin.html", usuarios=usuarios, total=total, q=q, rol=rol, roles=ROLES)


@app.post("/admin/usuarios")
@requiere("admin")
def crear_usuario():
    codigo = request.form.get("codigo", "").strip()
    nombre = request.form.get("nombre", "").strip()
    correo = request.form.get("correo", "").strip().lower()
    rol = request.form.get("rol", "")
    clave = request.form.get("clave", "").strip()
    if not (codigo and nombre and correo):
        flash("Código, nombre y correo son obligatorios.", "error")
    elif rol not in ROLES:
        flash("Rol inválido.", "error")
    elif not dominio_valido(correo):
        flash(f"El correo debe ser @{DOMINIO}.", "error")
    elif buscar_uno("SELECT 1 FROM usuarios WHERE correo=? OR codigo=?", (correo, codigo)):
        flash("Ya existe un usuario con ese correo o código.", "error")
    elif clave and not clave_valida(clave):
        flash("La contraseña debe tener mínimo 8 caracteres, con letras y números.", "error")
    else:
        clave = clave or clave_temporal()
        ejecutar("""INSERT INTO usuarios (codigo, nombre, correo, rol, clave_hash, debe_cambiar)
                    VALUES (?,?,?,?,?,1)""", (codigo, nombre, correo, rol, hashear(clave)))
        flash(f"Usuario creado: {correo}. Contraseña temporal: {clave} (debe cambiarla al entrar; "
              f"cópiala ahora, no se vuelve a mostrar).", "ok")
    return redirect(url_for("inicio_admin"))


@app.post("/admin/usuarios/<int:usuario_id>/reiniciar")
@requiere("admin")
def reiniciar_clave(usuario_id):
    """Recuperación de contraseña: se genera una temporal que el usuario debe cambiar."""
    usuario = buscar_uno("SELECT * FROM usuarios WHERE id=?", (usuario_id,))
    if usuario is None:
        abort(404)
    if usuario_id == g.usuario["id"]:
        # Si se reiniciara la propia, se cerraría la sesión y no alcanzaría a ver la clave nueva
        flash("Para cambiar tu propia contraseña usa \"Cambiar contraseña\" (arriba).", "error")
        return redirect(url_for("inicio_admin"))
    clave = clave_temporal()
    ejecutar("UPDATE usuarios SET clave_hash=?, debe_cambiar=1, token_sesion=NULL WHERE id=?",
             (hashear(clave), usuario_id))
    ejecutar("DELETE FROM intentos WHERE correo=?", (usuario["correo"],))
    flash(f"Contraseña temporal de {usuario['correo']}: {clave} (cópiala ahora, no se vuelve a mostrar).", "ok")
    return redirect(url_for("inicio_admin"))


@app.post("/admin/usuarios/<int:usuario_id>/activo")
@requiere("admin")
def activar_usuario(usuario_id):
    if buscar_uno("SELECT 1 FROM usuarios WHERE id=?", (usuario_id,)) is None:
        abort(404)
    if usuario_id == g.usuario["id"]:
        flash("No puedes desactivar tu propia cuenta.", "error")
        return redirect(url_for("inicio_admin"))
    activo = 1 if request.form.get("activo") == "1" else 0
    ejecutar("UPDATE usuarios SET activo=?, token_sesion=CASE WHEN ?=0 THEN NULL ELSE token_sesion END "
             "WHERE id=?", (activo, activo, usuario_id))
    return redirect(url_for("inicio_admin"))


@app.post("/admin/usuarios/<int:usuario_id>/eliminar")
@requiere("admin")
def eliminar_usuario(usuario_id):
    """Quita un usuario del sistema. Para conservar el historial es mejor desactivarlo."""
    usuario = buscar_uno("SELECT * FROM usuarios WHERE id=?", (usuario_id,))
    if usuario is None:
        abort(404)
    if usuario_id == g.usuario["id"]:
        flash("No puedes eliminar tu propia cuenta.", "error")
    elif usuario["rol"] == "docente" and buscar_uno("SELECT 1 FROM materias WHERE docente_id=?", (usuario_id,)):
        flash("Este docente tiene materias asignadas. Cámbialas a otro docente antes de eliminarlo.", "error")
    else:
        # Primero se borran los datos que dependen del usuario, luego el usuario
        ejecutar("DELETE FROM asistencias WHERE estudiante_id=?", (usuario_id,))
        ejecutar("DELETE FROM inscripciones WHERE estudiante_id=?", (usuario_id,))
        ejecutar("DELETE FROM intentos WHERE correo=?", (usuario["correo"],))
        ejecutar("DELETE FROM usuarios WHERE id=?", (usuario_id,))
        flash(f"Usuario eliminado: {usuario['correo']}.", "ok")
    return redirect(url_for("inicio_admin"))


@app.route("/admin/materias", methods=["GET", "POST"])
@requiere("admin")
def materias_admin():
    if request.method == "POST":
        codigo = request.form.get("codigo", "").strip()
        nombre = request.form.get("nombre", "").strip()
        grupo = request.form.get("grupo", "").strip()
        limite = request.form.get("limite", LIMITE_HORAS_DEFECTO, type=int)
        horas_clase = request.form.get("horas_clase", HORAS_CLASE_DEFECTO, type=int)
        docente = buscar_uno("SELECT id FROM usuarios WHERE correo=? AND rol='docente'",
                             (request.form.get("docente", "").strip().lower(),))
        if not (codigo and nombre and grupo):
            flash("Código, nombre y grupo son obligatorios.", "error")
        elif docente is None:
            flash("No existe un docente con ese correo.", "error")
        elif limite < 1 or horas_clase < 1:
            flash("El límite de horas y las horas por clase deben ser mayores que 0.", "error")
        elif buscar_uno("SELECT 1 FROM materias WHERE codigo=? AND grupo=?", (codigo, grupo)):
            flash("Ya existe ese grupo de esa materia.", "error")
        else:
            cursor = ejecutar("INSERT INTO materias (codigo, nombre, grupo, docente_id, limite, horas_clase) VALUES (?,?,?,?,?,?)",
                              (codigo, nombre, grupo, docente["id"], limite, horas_clase))
            flash("Materia creada.", "ok")
            return redirect(url_for("detalle_materia_admin", materia_id=cursor.lastrowid))
    materias = buscar("""SELECT m.*, u.nombre AS docente,
                         (SELECT COUNT(*) FROM inscripciones WHERE materia_id = m.id) AS inscritos
                         FROM materias m JOIN usuarios u ON u.id = m.docente_id
                         ORDER BY m.nombre, m.grupo""")
    return render_template("admin_materias.html", materias=materias)


@app.route("/admin/materia/<int:materia_id>", methods=["GET", "POST"])
@requiere("admin")
def detalle_materia_admin(materia_id):
    materia = buscar_uno("""SELECT m.*, u.correo AS docente_correo, u.nombre AS docente
                            FROM materias m JOIN usuarios u ON u.id = m.docente_id WHERE m.id=?""",
                         (materia_id,))
    if materia is None:
        abort(404)
    if request.method == "POST":
        accion = request.form.get("accion")
        if accion == "guardar":
            docente = buscar_uno("SELECT id FROM usuarios WHERE correo=? AND rol='docente'",
                                 (request.form.get("docente", "").strip().lower(),))
            limite = request.form.get("limite", 0, type=int)
            horas_clase = request.form.get("horas_clase", 0, type=int)
            if docente is None or limite < 1 or horas_clase < 1:
                flash("Revisa el correo del docente, el límite de horas y las horas por clase.", "error")
            else:
                ejecutar("UPDATE materias SET docente_id=?, limite=?, horas_clase=? WHERE id=?",
                         (docente["id"], limite, horas_clase, materia_id))
                flash("Cambios guardados.", "ok")
        elif accion == "inscribir":
            agregados, ya, faltan = 0, 0, []
            for correo in set(re.split(r"[\s,;]+", request.form.get("correos", "").lower())) - {""}:
                est = buscar_uno("SELECT id FROM usuarios WHERE correo=? AND rol='estudiante'", (correo,))
                if est is None:
                    faltan.append(correo)
                elif ejecutar("INSERT OR IGNORE INTO inscripciones (estudiante_id, materia_id, desde) VALUES (?,?,?)",
                              (est["id"], materia_id, time.time())).rowcount:
                    agregados += 1
                else:
                    ya += 1
            mensaje = f"Inscritos: {agregados}. Ya estaban: {ya}."
            if faltan:
                mensaje += " No se encontraron como estudiantes: " + ", ".join(faltan)
            flash(mensaje, "error" if faltan else "ok")
        elif accion == "quitar":
            if ejecutar("DELETE FROM inscripciones WHERE estudiante_id=? AND materia_id=?",
                        (request.form.get("estudiante_id", type=int), materia_id)).rowcount:
                flash("Estudiante retirado de la materia.", "ok")
        elif accion == "eliminar":
            # Se borra la materia con sus clases, asistencias e inscripciones
            ejecutar("DELETE FROM asistencias WHERE sesion_id IN (SELECT id FROM sesiones WHERE materia_id=?)",
                     (materia_id,))
            ejecutar("DELETE FROM sesiones WHERE materia_id=?", (materia_id,))
            ejecutar("DELETE FROM inscripciones WHERE materia_id=?", (materia_id,))
            ejecutar("DELETE FROM materias WHERE id=?", (materia_id,))
            flash(f"Materia eliminada: {materia['codigo']} {materia['nombre']} (grupo {materia['grupo']}).", "ok")
            return redirect(url_for("materias_admin"))
        return redirect(url_for("detalle_materia_admin", materia_id=materia_id))
    inscritos = buscar("""SELECT u.id, u.codigo, u.nombre, u.correo FROM usuarios u
                          JOIN inscripciones i ON i.estudiante_id = u.id
                          WHERE i.materia_id = ? ORDER BY u.nombre""", (materia_id,))
    return render_template("admin_materia.html", materia=materia, inscritos=inscritos)


if __name__ == "__main__":
    # waitress es un servidor que atiende muchas personas a la vez (RNF02)
    from waitress import serve
    print("Sistema encendido: abre http://127.0.0.1:8000  (para detenerlo: Ctrl+C)")
    # connection_limit: por defecto waitress acepta solo 100 conexiones abiertas a la vez;
    # una clase grande (los celulares dejan conexiones abiertas) podría quedar esperando.
    # channel_timeout: cierra las conexiones que llevan 30 s sin usarse.
    serve(app, host="0.0.0.0", port=8000, threads=32, connection_limit=1000, channel_timeout=30)
