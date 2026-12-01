"""Pruebas automáticas. Ejecutar:  py -m pytest -q"""
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
_dir = tempfile.mkdtemp()
os.environ["ASISTENCIA_DB"] = os.path.join(_dir, "prueba.db")
sys.path.insert(0, str(RAIZ))

import pytest  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
import app as aplicacion  # noqa: E402
import importar  # noqa: E402
import totp  # noqa: E402
import basedatos  # noqa: E402

def _credencial(correo):
    hoja = load_workbook(RAIZ / "credenciales_simuladas.xlsx", read_only=True)["todos"]
    return next((f[2], f[4]) for f in hoja.iter_rows(min_row=2, values_only=True) if f[2] == correo)


DOCENTE = _credencial("felipe.pabon@unipamplona.edu.co")
ADMIN = _credencial("daniel.diaz@unipamplona.edu.co")


@pytest.fixture(scope="module", autouse=True)
def cargar_datos():
    importar.importar(str(RAIZ / "datos_simulados.xlsx"), _dir)


def clave_de(correo):
    hoja = load_workbook(RAIZ / "credenciales_simuladas.xlsx", read_only=True)["todos"]
    for fila in hoja.iter_rows(values_only=True):
        if fila and correo in [str(c).lower() for c in fila if c]:
            return [str(c) for c in fila if c][-1]


def nuevo_cliente():
    c = aplicacion.app.test_client()
    c.get("/")
    return c


def token(c):
    with c.session_transaction() as s:
        s.setdefault("csrf", "tok")
        return s["csrf"]


def entrar(correo, clave, c=None):
    c = c or nuevo_cliente()
    r = c.post("/", data={"correo": correo, "clave": clave, "csrf": token(c)})
    return c, r


def enviar(c, url, **datos):
    datos["csrf"] = token(c)
    return c.post(url, data=datos)


def basedatos_filas(sql, datos=()):
    con = basedatos.conectar()
    filas = con.execute(sql, datos).fetchall()
    con.close()
    return filas


def estudiante_con_clave(n=0):
    correo = basedatos_filas("SELECT correo FROM usuarios WHERE rol='estudiante' ORDER BY id")[n]["correo"]
    return correo, clave_de(correo)


def esperar_codigo_estable(intervalo=30):
    if totp.segundos_restantes(intervalo) <= 2:
        time.sleep(2.5)


def iniciar_clase_docente(materia_codigo="SIS301", intervalo=30, grupo="A"):
    """Entra como el docente de esa materia y grupo, e inicia una clase."""
    fila = basedatos_filas("""SELECT m.id, u.correo FROM materias m JOIN usuarios u ON u.id = m.docente_id
                              WHERE m.codigo=? AND m.grupo=?""", (materia_codigo, grupo))[0]
    mid = fila["id"]
    d, _ = entrar(fila["correo"], clave_de(fila["correo"]))
    r = enviar(d, "/docente/iniciar", materia_id=mid, intervalo=intervalo)
    sid = int(r.headers["Location"].rstrip("/").split("/")[-1])
    return d, mid, sid


def estudiantes_de(materia_id):
    return [r["correo"] for r in basedatos_filas(
        "SELECT u.correo FROM usuarios u JOIN inscripciones i ON i.estudiante_id=u.id "
        "WHERE i.materia_id=? ORDER BY u.id", (materia_id,))]


# ---------------- RF01 y RNF03 ----------------
def test_dominio_no_institucional_rechazado():
    c, r = entrar("alguien@gmail.com", "x")
    assert r.status_code == 403


def test_clave_incorrecta():
    c, r = entrar(DOCENTE[0], "mala")
    assert r.status_code == 401


def test_login_correcto_redirige_por_rol():
    c, r = entrar(*DOCENTE)
    assert r.status_code == 302 and r.headers["Location"].endswith("/docente")
    c, r = entrar(*ADMIN)
    assert r.headers["Location"].endswith("/admin")


def test_solo_una_sesion_activa():
    c1, _ = entrar(*DOCENTE)
    assert c1.get("/docente").status_code == 200
    c2, _ = entrar(*DOCENTE)
    r = c1.get("/docente")
    assert r.status_code == 302            # la primera sesión se cerró
    assert c2.get("/docente").status_code == 200


def test_roles_protegidos():
    est, clave = estudiante_con_clave()
    c, _ = entrar(est, clave)
    assert c.get("/docente").status_code == 403
    assert c.get("/admin").status_code == 403
    assert nuevo_cliente().get("/docente").status_code == 302


def test_post_sin_csrf_rechazado():
    c = nuevo_cliente()
    r = c.post("/", data={"correo": DOCENTE[0], "clave": DOCENTE[1]})
    assert r.status_code == 302                          # no entra: vuelve con un aviso
    assert "expirado" in c.get("/").get_data(as_text=True)
    assert c.get("/docente").status_code == 302          # sigue sin sesión


def test_bloqueo_por_intentos_fallidos():
    correo = "daniel.diaz@unipamplona.edu.co"
    for _ in range(5):
        entrar(correo, "incorrecta")
    c, r = entrar(correo, ADMIN[1])
    assert r.status_code == 429
    con = basedatos.conectar()
    con.execute("DELETE FROM intentos")
    con.commit(); con.close()
    c, r = entrar(correo, ADMIN[1])
    assert r.status_code == 302


# ---------------- Código dinámico (RF02, RF03) ----------------
def test_totp_formato_y_cambio():
    cod = totp.codigo_en("secreto", 30, 1000)
    assert totp.formato_valido(cod)
    assert totp.codigo_en("secreto", 30, 1000) == totp.codigo_en("secreto", 30, 1015)
    assert totp.codigo_en("secreto", 30, 1000) != totp.codigo_en("secreto", 30, 1030)


def test_registro_con_codigo_flujo_completo():
    d, mid, sid = iniciar_clase_docente("SIS301")
    est, clave = estudiante_con_clave_de(mid, 0)
    e, _ = entrar(est, clave)
    esperar_codigo_estable()
    secreto = basedatos_filas("SELECT secreto FROM sesiones WHERE id=?", (sid,))[0]["secreto"]
    r = enviar(e, "/estudiante/registrar", codigo="ZZZZZZ")
    assert "inválido" in e.get("/estudiante").get_data(as_text=True)
    esperar_codigo_estable()
    enviar(e, "/estudiante/registrar", codigo=totp.codigo_actual(secreto, 30).lower())
    assert "Asistencia exitosa" in e.get("/estudiante").get_data(as_text=True)
    enviar(e, "/estudiante/registrar", codigo=totp.codigo_actual(secreto, 30))
    assert "Ya tenías" in e.get("/estudiante").get_data(as_text=True)
    n = basedatos_filas("SELECT COUNT(*) n FROM asistencias WHERE sesion_id=?", (sid,))[0]["n"]
    assert n == 1
    enviar(d, f"/docente/clase/{sid}/cerrar")


def estudiante_con_clave_de(materia_id, n):
    correo = estudiantes_de(materia_id)[n]
    return correo, clave_de(correo)


def test_gracia_del_codigo_anterior(monkeypatch):
    # El código anterior se acepta solo en los primeros segundos después de cambiar
    viejo = totp.codigo_en("s", 30, 1000 * 30 - 1)               # vigente justo antes del cambio
    monkeypatch.setattr(totp.time, "time", lambda: 1000 * 30 + 3)  # 3 s después del cambio
    assert totp.verificar("s", 30, viejo, gracia=8)
    assert not totp.verificar("s", 30, viejo, gracia=0)
    monkeypatch.setattr(totp.time, "time", lambda: 1000 * 30 + 9)  # 9 s después: ya no
    assert not totp.verificar("s", 30, viejo, gracia=8)
    dos_atras = totp.codigo_en("s", 30, 999 * 30 - 1)
    monkeypatch.setattr(totp.time, "time", lambda: 1000 * 30 + 1)
    assert not totp.verificar("s", 30, dos_atras, gracia=8)      # nunca el de hace dos cambios


def test_codigo_anterior_no_sirve_pasada_la_gracia():
    d, mid, sid = iniciar_clase_docente("SIS205")
    est, clave = estudiante_con_clave_de(mid, 0)
    e, _ = entrar(est, clave)
    secreto = basedatos_filas("SELECT secreto FROM sesiones WHERE id=?", (sid,))[0]["secreto"]
    while time.time() % 30 < aplicacion.GRACIA_SEGUNDOS + 1 or totp.segundos_restantes(30) <= 2:
        time.sleep(0.5)
    viejo = totp.codigo_en(secreto, 30, time.time() - 30)
    enviar(e, "/estudiante/registrar", codigo=viejo)
    assert "inválido" in e.get("/estudiante").get_data(as_text=True)
    enviar(d, f"/docente/clase/{sid}/cerrar")


def test_intervalo_elegido_y_invalido():
    d, mid, sid = iniciar_clase_docente("SIS410", intervalo=45)
    assert basedatos_filas("SELECT intervalo FROM sesiones WHERE id=?", (sid,))[0]["intervalo"] == 45
    enviar(d, f"/docente/clase/{sid}/cerrar")
    r = enviar(d, "/docente/iniciar", materia_id=mid, intervalo=7)
    sid2 = int(r.headers["Location"].rstrip("/").split("/")[-1])
    assert basedatos_filas("SELECT intervalo FROM sesiones WHERE id=?", (sid2,))[0]["intervalo"] == 30
    enviar(d, f"/docente/clase/{sid2}/cerrar")


def test_estudiante_no_inscrito_no_registra():
    d, mid, sid = iniciar_clase_docente("MAT201")
    inscritos = set(estudiantes_de(mid))
    todos = [r["correo"] for r in basedatos_filas("SELECT correo FROM usuarios WHERE rol='estudiante'")]
    fuera = next(c for c in todos if c not in inscritos)
    e, _ = entrar(fuera, clave_de(fuera))
    secreto = basedatos_filas("SELECT secreto FROM sesiones WHERE id=?", (sid,))[0]["secreto"]
    esperar_codigo_estable()
    enviar(e, "/estudiante/registrar", codigo=totp.codigo_actual(secreto, 30))
    assert basedatos_filas("SELECT COUNT(*) n FROM asistencias WHERE sesion_id=?", (sid,))[0]["n"] == 0
    enviar(d, f"/docente/clase/{sid}/cerrar")


# ---------------- Docente: manual, historial, reportes (RF04, RF06) ----------------
def test_manual_cierre_correccion_y_reportes():
    d, mid, sid = iniciar_clase_docente("SIS120")
    est_id = basedatos_filas("SELECT estudiante_id FROM inscripciones WHERE materia_id=? ORDER BY estudiante_id", (mid,))[0][0]
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=est_id, presente=1)
    assert "Presente (manual)" in d.get(f"/docente/clase/{sid}").get_data(as_text=True)
    enviar(d, f"/docente/clase/{sid}/cerrar")
    # corrección en clase cerrada
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=est_id, presente=0)
    assert basedatos_filas("SELECT COUNT(*) n FROM asistencias WHERE sesion_id=?", (sid,))[0]["n"] == 0
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=est_id, presente=1)
    assert "refresh" not in d.get(f"/docente/clase/{sid}").get_data(as_text=True)
    r = d.get(f"/docente/materia/{mid}/reporte.xlsx")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    r = d.get(f"/docente/materia/{mid}/reporte.csv")
    texto = r.data.decode("utf-8-sig")
    assert "Presente" in texto and "% Asistencia" in texto
    assert d.get(f"/docente/materia/{mid}/reporte.pdf").status_code == 404


def test_docente_no_ve_materia_ajena():
    d, _ = entrar(*DOCENTE)
    assert d.get("/docente/materia/9999/clases").status_code == 404


# ---------------- Seguimiento (RF05) ----------------
def test_seguimiento_estudiante():
    d, mid, sid = iniciar_clase_docente("SIS301")
    enviar(d, f"/docente/clase/{sid}/cerrar")
    est, clave = estudiante_con_clave_de(mid, 1)
    e, _ = entrar(est, clave)
    html = e.get("/estudiante").get_data(as_text=True)
    assert "Mis materias" in html
    uid = basedatos_filas("SELECT id FROM usuarios WHERE correo=?", (est,))[0]["id"]
    with aplicacion.app.test_request_context():
        datos = aplicacion.seguimiento(uid)
    sis = next(m for m in datos if m["codigo"] == "SIS301")
    assert sis["ausentes"] == sis["clases"] - sis["asistidas"] and sis["horas_falla"] >= sis["horas_clase"]
    assert e.get(f"/estudiante/materia/{mid}").status_code == 200


# ---------------- Contraseñas y admin ----------------
def test_cambio_de_clave():
    est, clave = estudiante_con_clave(5)
    e, _ = entrar(est, clave)
    enviar(e, "/clave", actual=clave, nueva="solonumeros", repetir="solonumeros")
    assert basedatos_filas("SELECT debe_cambiar FROM usuarios WHERE correo=?", (est,))[0][0] == 0
    r = enviar(e, "/clave", actual=clave, nueva="Nueva1234", repetir="Nueva1234")
    assert r.status_code == 302
    c, r = entrar(est, "Nueva1234")
    assert r.status_code == 302
    c = nuevo_cliente()
    # restaurar para no afectar otros tests
    e2, _ = entrar(est, "Nueva1234")
    enviar(e2, "/clave", actual="Nueva1234", nueva=clave, repetir=clave)


def test_admin_crea_usuario_y_clave_temporal_obligatoria():
    a, _ = entrar(*ADMIN)
    enviar(a, "/admin/usuarios", codigo="T001", nombre="Nuevo Prueba", correo="nuevo.prueba@unipamplona.edu.co",
           rol="estudiante", clave="")
    html = a.get("/admin").get_data(as_text=True)
    encontrado = re.search(r"Contraseña temporal: (\w+)", html)
    assert encontrado is not None
    temporal = encontrado.group(1)
    n, r = entrar("nuevo.prueba@unipamplona.edu.co", temporal)
    assert r.status_code == 302
    assert n.get("/estudiante").headers["Location"].endswith("/clave")
    # correo de otro dominio
    enviar(a, "/admin/usuarios", codigo="T002", nombre="X", correo="x@gmail.com", rol="estudiante", clave="")
    assert not basedatos_filas("SELECT 1 FROM usuarios WHERE codigo='T002'")


def test_admin_reinicia_desactiva_e_inscribe():
    a, _ = entrar(*ADMIN)
    uid = basedatos_filas("SELECT id FROM usuarios WHERE codigo='T001'")[0]["id"]
    enviar(a, f"/admin/usuarios/{uid}/reiniciar")
    assert basedatos_filas("SELECT debe_cambiar FROM usuarios WHERE id=?", (uid,))[0][0] == 1
    enviar(a, f"/admin/usuarios/{uid}/activo", activo=0)
    c, r = entrar("nuevo.prueba@unipamplona.edu.co", "lo-que-sea")
    mid = basedatos_filas("SELECT id FROM materias WHERE codigo='SIS301'")[0]["id"]
    enviar(a, f"/admin/materia/{mid}", accion="inscribir",
           correos="nuevo.prueba@unipamplona.edu.co nuevo.prueba@unipamplona.edu.co")
    assert basedatos_filas("SELECT COUNT(*) n FROM inscripciones WHERE estudiante_id=?", (uid,))[0]["n"] == 1
    enviar(a, f"/admin/materia/{mid}", accion="quitar", estudiante_id=uid)
    assert basedatos_filas("SELECT COUNT(*) n FROM inscripciones WHERE estudiante_id=?", (uid,))[0]["n"] == 0
    yo = basedatos_filas("SELECT id FROM usuarios WHERE rol='admin'")[0]["id"]
    enviar(a, f"/admin/usuarios/{yo}/activo", activo=0)
    assert basedatos_filas("SELECT activo FROM usuarios WHERE id=?", (yo,))[0][0] == 1


# ---------------- QR, peso, importador, concurrencia ----------------
def test_qr_y_compresion():
    c = nuevo_cliente()
    r = c.get("/qr.svg")
    assert r.status_code == 200 and b"<svg" in r.data
    r = c.get("/", headers={"Accept-Encoding": "gzip"})
    assert len(r.data) < 1_000_000


def test_importador_no_duplica():
    r = importar.importar(str(RAIZ / "datos_simulados.xlsx"), _dir)
    assert r["usuarios"] == 0 and r["materias"] == 0 and r["inscripciones"] == 0 and r["omitidos"] > 0


def test_60_registros_simultaneos():
    d, mid, sid = iniciar_clase_docente("HUM110")
    secreto = basedatos_filas("SELECT secreto FROM sesiones WHERE id=?", (sid,))[0]["secreto"]
    correos = estudiantes_de(mid)
    assert len(correos) == 60
    clientes = [entrar(c, clave_de(c))[0] for c in correos]
    esperar_codigo_estable()
    codigo = totp.codigo_actual(secreto, 30)
    inicio = time.time()
    with ThreadPoolExecutor(60) as ex:
        list(ex.map(lambda c: enviar(c, "/estudiante/registrar", codigo=codigo), clientes))
    duracion = time.time() - inicio
    n = basedatos_filas("SELECT COUNT(*) n FROM asistencias WHERE sesion_id=?", (sid,))[0]["n"]
    assert n == len(correos) and duracion < 3
    enviar(d, f"/docente/clase/{sid}/cerrar")


# ---------------- Puntualidad: tarde a los 15 min, código hasta los 30 min ----------------
def _clase_con_inicio_hace(minutos, materia="SIS120"):
    d, mid, sid = iniciar_clase_docente(materia)
    con = basedatos.conectar()
    con.execute("UPDATE sesiones SET inicio=? WHERE id=?", (time.time() - minutos * 60, sid))
    con.commit(); con.close()
    secreto = basedatos_filas("SELECT secreto FROM sesiones WHERE id=?", (sid,))[0]["secreto"]
    return d, mid, sid, secreto


def _registrar(mid, secreto, n):
    est, clave = estudiante_con_clave_de(mid, n)
    e, _ = entrar(est, clave)
    esperar_codigo_estable()
    enviar(e, "/estudiante/registrar", codigo=totp.codigo_actual(secreto, 30))
    uid = basedatos_filas("SELECT id FROM usuarios WHERE correo=?", (est,))[0]["id"]
    return uid


def test_llegada_puntual_tarde_y_fuera_de_limite():
    for minutos, esperado in [(5, "puntual"), (14, "puntual"), (16, "tarde"), (29, "tarde"), (31, None)]:
        d, mid, sid, secreto = _clase_con_inicio_hace(minutos)
        uid = _registrar(mid, secreto, 2)
        fila = basedatos_filas("SELECT estado FROM asistencias WHERE sesion_id=? AND estudiante_id=?", (sid, uid))
        if esperado is None:
            assert not fila
        else:
            assert fila and fila[0]["estado"] == esperado, (minutos, esperado)
        enviar(d, f"/docente/clase/{sid}/cerrar")


def test_reporte_muestra_tarde_y_manual_tras_limite():
    d, mid, sid, secreto = _clase_con_inicio_hace(20)
    _registrar(mid, secreto, 3)
    est_id = basedatos_filas("SELECT estudiante_id FROM inscripciones WHERE materia_id=? ORDER BY estudiante_id", (mid,))[4][0]
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=est_id, presente=1)   # el docente puede marcar siempre
    enviar(d, f"/docente/clase/{sid}/cerrar")
    texto = d.get(f"/docente/materia/{mid}/reporte.csv").data.decode("utf-8-sig")
    assert "Tarde" in texto and "Tardanzas" in texto


# ---------------- Horas de falla y pérdida por inasistencia ----------------
def test_funciones_de_horas():
    m = {"horas_clase": 4, "limite": 6}
    assert aplicacion.horas_de_falla(m, 1, []) == 4            # no fue: pierde las 4 horas
    assert aplicacion.horas_de_falla(m, 2, [1.0]) == 5         # 1 ausencia (4) + 1 hora tarde
    assert aplicacion.estado_por_horas(m, 1) == "normal"
    assert aplicacion.estado_por_horas(m, 2) == "riesgo"
    assert aplicacion.estado_por_horas(m, 6) == "perdida"


def test_estudiante_pierde_materia_con_6_horas():
    a, _ = entrar(*ADMIN)
    enviar(a, "/admin/materias", codigo="HRS1", nombre="Prueba Horas", grupo="A",
           docente=DOCENTE[0], limite=6, horas_clase=4)
    mid = basedatos_filas("SELECT id FROM materias WHERE codigo='HRS1'")[0]["id"]
    est, clave = estudiante_con_clave(10)
    enviar(a, f"/admin/materia/{mid}", accion="inscribir", correos=est)
    uid = basedatos_filas("SELECT id FROM usuarios WHERE correo=?", (est,))[0]["id"]
    d, _ = entrar(*DOCENTE)
    e, _ = entrar(est, clave)

    def clase_cerrada(horas=None):
        r = enviar(d, "/docente/iniciar", materia_id=mid, intervalo=30)
        sid = int(r.headers["Location"].rstrip("/").split("/")[-1])
        if horas is not None:
            enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=uid, presente=1, horas_falla=horas)
        enviar(d, f"/docente/clase/{sid}/cerrar")
        return sid

    sid1 = clase_cerrada()                     # no asistió: 4 horas
    s = [m for m in estado_todas(uid) if m["codigo"] == "HRS1"][0]
    assert s["horas_falla"] == 4 and s["estado"] == "riesgo"
    clase_cerrada(horas=2)                     # llegó 2 horas tarde (manual): 4 + 2 = 6
    s = [m for m in estado_todas(uid) if m["codigo"] == "HRS1"][0]
    assert s["horas_falla"] == 6 and s["estado"] == "perdida"
    assert "Pierde la materia por inasistencia" in e.get("/estudiante").get_data(as_text=True)
    texto = d.get(f"/docente/materia/{mid}/reporte.csv").data.decode("utf-8-sig")
    assert "PIERDE POR INASISTENCIA" in texto and "Horas de falla" in texto
    # corrección: el docente baja las horas de la 1.ª clase y deja de perder la materia
    enviar(d, f"/docente/clase/{sid1}/manual", estudiante_id=uid, presente=1, horas_falla=0)
    s = [m for m in estado_todas(uid) if m["codigo"] == "HRS1"][0]
    assert s["horas_falla"] == 2 and s["estado"] == "riesgo"


def estado_todas(uid):
    with aplicacion.app.test_request_context():
        return aplicacion.seguimiento(uid)


def test_tarde_con_codigo_cuenta_1_hora():
    d, mid, sid, secreto = _clase_con_inicio_hace(20, "SIS410")
    uid = _registrar(mid, secreto, 6)
    fila = basedatos_filas("SELECT horas_falla FROM asistencias WHERE sesion_id=? AND estudiante_id=?", (sid, uid))
    assert fila[0]["horas_falla"] == 1
    enviar(d, f"/docente/clase/{sid}/cerrar")


# ---------------- Admin elimina usuarios ----------------
def test_admin_elimina_usuarios_con_reglas():
    a, _ = entrar(*ADMIN)
    for cod, rol in (("E901", "estudiante"), ("D901", "docente"), ("A901", "admin")):
        enviar(a, "/admin/usuarios", codigo=cod, nombre="Borrar " + cod, correo=cod.lower() + "@unipamplona.edu.co",
               rol=rol, clave="")
    ids = {c: basedatos_filas("SELECT id FROM usuarios WHERE codigo=?", (c,))[0]["id"] for c in ("E901", "D901", "A901")}
    # estudiante con inscripción y asistencia se elimina junto con sus datos
    mid = basedatos_filas("SELECT id FROM materias WHERE codigo='SIS301'")[0]["id"]
    enviar(a, f"/admin/materia/{mid}", accion="inscribir", correos="e901@unipamplona.edu.co")
    enviar(a, f"/admin/usuarios/{ids['E901']}/eliminar")
    assert not basedatos_filas("SELECT 1 FROM usuarios WHERE id=?", (ids["E901"],))
    assert not basedatos_filas("SELECT 1 FROM inscripciones WHERE estudiante_id=?", (ids["E901"],))
    # docente con materias no se elimina; sin materias sí
    enviar(a, "/admin/materias", codigo="D901M", nombre="X", grupo="A", docente="d901@unipamplona.edu.co", limite=6, horas_clase=4)
    enviar(a, f"/admin/usuarios/{ids['D901']}/eliminar")
    assert basedatos_filas("SELECT 1 FROM usuarios WHERE id=?", (ids["D901"],))
    con = basedatos.conectar(); con.execute("DELETE FROM materias WHERE codigo='D901M'"); con.commit(); con.close()
    enviar(a, f"/admin/usuarios/{ids['D901']}/eliminar")
    assert not basedatos_filas("SELECT 1 FROM usuarios WHERE id=?", (ids["D901"],))
    # otro admin se puede eliminar; uno mismo no
    enviar(a, f"/admin/usuarios/{ids['A901']}/eliminar")
    assert not basedatos_filas("SELECT 1 FROM usuarios WHERE id=?", (ids["A901"],))
    yo = basedatos_filas("SELECT id FROM usuarios WHERE correo=?", (ADMIN[0],))[0]["id"]
    enviar(a, f"/admin/usuarios/{yo}/eliminar")
    assert basedatos_filas("SELECT 1 FROM usuarios WHERE id=?", (yo,))
    # un estudiante no puede usar la ruta
    est, clave = estudiante_con_clave(20)
    e, _ = entrar(est, clave)
    assert enviar(e, f"/admin/usuarios/{ids['A901']}/eliminar").status_code == 403


# ---------------- Correcciones de la revisión ----------------
def test_datos_simulados_cantidades():
    roles = {r["rol"]: r["n"] for r in basedatos_filas("SELECT rol, COUNT(*) n FROM usuarios WHERE codigo NOT LIKE 'T%' "
                                                     "AND codigo NOT LIKE '_9%' GROUP BY rol")}
    assert roles["admin"] == 3 and roles["docente"] == 8 and roles["estudiante"] == 60


def test_misma_materia_dos_grupos():
    grupos = basedatos_filas("SELECT grupo FROM materias WHERE codigo='SIS301' ORDER BY grupo")
    assert [g["grupo"] for g in grupos] == ["A", "B"]
    a, _ = entrar(*ADMIN)
    enviar(a, "/admin/materias", codigo="SIS301", nombre="Ingeniería de Software", grupo="C",
           docente=DOCENTE[0], limite=6, horas_clase=4)
    assert basedatos_filas("SELECT 1 FROM materias WHERE codigo='SIS301' AND grupo='C'")
    enviar(a, "/admin/materias", codigo="SIS301", nombre="Repetida", grupo="C",
           docente=DOCENTE[0], limite=6, horas_clase=4)
    assert len(basedatos_filas("SELECT 1 FROM materias WHERE codigo='SIS301' AND grupo='C'")) == 1


def test_pagina_de_clase_no_se_recarga_y_codigo_aparte():
    d, mid, sid = iniciar_clase_docente("SIS120")
    html = d.get(f"/docente/clase/{sid}").get_data(as_text=True)
    assert "http-equiv=\"refresh\"" not in html and f"/docente/clase/{sid}/codigo" in html
    marco = d.get(f"/docente/clase/{sid}/codigo").get_data(as_text=True)
    assert "location.reload" in marco and "Registrados" in marco
    assert "4 (ausente)" in html and 'max="4"' in html     # horas de la clase visibles
    enviar(d, f"/docente/clase/{sid}/cerrar")
    assert "cerrada" in d.get(f"/docente/clase/{sid}/codigo").get_data(as_text=True)


def test_doble_clic_no_crea_dos_clases():
    d, mid, sid = iniciar_clase_docente("SIS120")
    r = enviar(d, "/docente/iniciar", materia_id=mid, intervalo=30)
    assert r.headers["Location"].endswith(f"/docente/clase/{sid}")
    con = basedatos.conectar()
    with pytest.raises(basedatos.sqlite3.IntegrityError):
        con.execute("INSERT INTO sesiones (materia_id, inicio, secreto) VALUES (?, 0, 'x')", (mid,))
    con.close()
    enviar(d, f"/docente/clase/{sid}/cerrar")


def test_clase_olvidada_se_cierra_sola():
    d, mid, sid = iniciar_clase_docente("SIS250")
    con = basedatos.conectar()
    con.execute("UPDATE sesiones SET inicio=? WHERE id=?", (time.time() - 6 * 3600, sid))
    con.commit(); con.close()
    aplicacion._ultima_revision[0] = 0
    d.get("/docente")
    assert basedatos_filas("SELECT activa FROM sesiones WHERE id=?", (sid,))[0]["activa"] == 0


def test_horas_manual_se_redondea_y_paginas_de_error():
    d, mid, sid = iniciar_clase_docente("SIS120")
    est_id = basedatos_filas("SELECT estudiante_id FROM inscripciones WHERE materia_id=? ORDER BY estudiante_id", (mid,))[7][0]
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=est_id, presente=1, horas_falla="1.3")
    assert basedatos_filas("SELECT horas_falla FROM asistencias WHERE sesion_id=? AND estudiante_id=?",
                           (sid, est_id))[0][0] == 1.5
    for raro in ("inf", "-inf", "1e308"):
        assert enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=est_id, presente=1, horas_falla=raro).status_code == 302
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=est_id, presente=1, horas_falla="nan")
    assert basedatos_filas("SELECT horas_falla FROM asistencias WHERE sesion_id=? AND estudiante_id=?",
                           (sid, est_id))[0][0] == 0
    enviar(d, f"/docente/clase/{sid}/cerrar")
    r = d.get("/no-existe")
    assert r.status_code == 404 and "Página no encontrada" in r.get_data(as_text=True)


def test_migracion_de_base_anterior(tmp_path):
    # Base de la versión anterior: materias.codigo único. Al abrirla se debe convertir sin perder datos.
    ruta = tmp_path / "vieja.db"
    con = basedatos.sqlite3.connect(ruta)
    con.executescript("""
        CREATE TABLE usuarios (id INTEGER PRIMARY KEY AUTOINCREMENT, codigo TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL,
            correo TEXT UNIQUE NOT NULL, rol TEXT NOT NULL, clave_hash TEXT NOT NULL, token_sesion TEXT,
            activo INTEGER NOT NULL DEFAULT 1, debe_cambiar INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE materias (id INTEGER PRIMARY KEY AUTOINCREMENT, codigo TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL,
            grupo TEXT NOT NULL, docente_id INTEGER NOT NULL REFERENCES usuarios(id), limite INTEGER NOT NULL DEFAULT 6,
            horas_clase INTEGER NOT NULL DEFAULT 4);
        CREATE TABLE inscripciones (estudiante_id INTEGER NOT NULL REFERENCES usuarios(id),
            materia_id INTEGER NOT NULL REFERENCES materias(id), UNIQUE (estudiante_id, materia_id));
        INSERT INTO usuarios (codigo, nombre, correo, rol, clave_hash) VALUES ('D1','D','d@x','docente','h');
        INSERT INTO materias (codigo, nombre, grupo, docente_id) VALUES ('M1','Materia','A',1);
        INSERT INTO inscripciones VALUES (1, 1);""")
    con.commit(); con.close()
    anterior = basedatos.RUTA
    basedatos.RUTA = str(ruta)
    try:
        basedatos.crear_tablas()
        basedatos.crear_tablas()                      # dos veces: no debe fallar
    finally:
        basedatos.RUTA = anterior
    con = basedatos.sqlite3.connect(ruta)
    con.execute("INSERT INTO materias (codigo, nombre, grupo, docente_id) VALUES ('M1','Materia','B',1)")
    assert con.execute("SELECT COUNT(*) FROM materias").fetchone()[0] == 2
    assert con.execute("SELECT COUNT(*) FROM inscripciones").fetchone()[0] == 1
    esquema = con.execute("SELECT sql FROM sqlite_master WHERE name='inscripciones'").fetchone()[0]
    assert "materias_vieja" not in esquema
    con.close()


def test_excel_decorado_cuentas_correctas():
    from openpyxl import load_workbook
    import io as _io
    d, mid, sid = iniciar_clase_docente("SIS250")
    ids = [r[0] for r in basedatos_filas("SELECT estudiante_id FROM inscripciones WHERE materia_id=? ORDER BY estudiante_id", (mid,))]
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=ids[0], presente=1, horas_falla=0)
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=ids[1], presente=1, horas_falla=1)
    enviar(d, f"/docente/clase/{sid}/cerrar")
    libro = load_workbook(_io.BytesIO(d.get(f"/docente/materia/{mid}/reporte.xlsx").data))
    assert libro.sheetnames == ["Asistencia", "Clases"]
    assert libro["Asistencia"]["A1"].value == "UNIVERSIDAD DE PAMPLONA"
    hoja = libro["Clases"]
    fila = [c.value for c in hoja[hoja.max_row]]          # la última clase es la de esta prueba
    total = len(ids)
    assert fila[4:7] == [1, 1, total - 2]                        # presentes, tardes, ausentes
    assert fila[7] == round(100 * 2 / total, 1)


def test_inscrito_tarde_no_cuenta_clases_anteriores():
    # Una clase ya dictada y cerrada; después el admin inscribe a un estudiante nuevo.
    d, mid, sid = iniciar_clase_docente("SIS410")
    enviar(d, f"/docente/clase/{sid}/cerrar")
    a, _ = entrar(*ADMIN)
    enviar(a, "/admin/usuarios", codigo="T777", nombre="Llega Tarde", correo="llega.tarde@unipamplona.edu.co",
           rol="estudiante", clave="Clave12345")
    enviar(a, f"/admin/materia/{mid}", accion="inscribir", correos="llega.tarde@unipamplona.edu.co")
    uid = basedatos_filas("SELECT id FROM usuarios WHERE codigo='T777'")[0]["id"]
    s = [m for m in estado_todas(uid) if m["id"] == mid][0]
    assert s["clases"] == 0 and s["horas_falla"] == 0 and s["estado"] == "normal"
    # No aparece en la lista de esa clase ni se le puede marcar
    assert "Llega Tarde" not in d.get(f"/docente/clase/{sid}").get_data(as_text=True)
    assert enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=uid, presente=1).status_code == 404
    # En el reporte esa clase sale como "No inscrito"
    texto = d.get(f"/docente/materia/{mid}/reporte.csv").data.decode("utf-8-sig")
    fila = next(l for l in texto.splitlines() if "Llega Tarde" in l)
    assert "No inscrito" in fila and "Ausente" not in fila
    # La siguiente clase sí le cuenta
    d2, _, sid2 = iniciar_clase_docente("SIS410")
    enviar(d2, f"/docente/clase/{sid2}/cerrar")
    s = [m for m in estado_todas(uid) if m["id"] == mid][0]
    assert s["clases"] == 1 and s["horas_falla"] == 3


def test_quitado_de_la_materia_no_infla_conteos():
    d, mid, sid = iniciar_clase_docente("FIS101")
    ids = [r[0] for r in basedatos_filas("SELECT estudiante_id FROM inscripciones WHERE materia_id=? ORDER BY estudiante_id", (mid,))]
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=ids[0], presente=1)
    enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=ids[1], presente=1)
    a, _ = entrar(*ADMIN)
    enviar(a, f"/admin/materia/{mid}", accion="quitar", estudiante_id=ids[0])
    marco = d.get(f"/docente/clase/{sid}/codigo").get_data(as_text=True)
    assert f"1 de {len(ids) - 1}" in marco
    assert enviar(d, f"/docente/clase/{sid}/manual", estudiante_id=ids[1], presente=5).status_code == 400
    enviar(d, f"/docente/clase/{sid}/cerrar")
    html = d.get(f"/docente/materia/{mid}/clases").get_data(as_text=True)
    assert f"1 de {len(ids) - 1}" in html


def test_correo_con_espacios_y_nombre_de_archivo_seguro():
    c, r = entrar("ana maria@unipamplona.edu.co", "x")
    assert r.status_code == 403
    a, _ = entrar(*ADMIN)
    enviar(a, "/admin/materias", codigo="ÁRT 1", nombre="Arte", grupo="Ñ", docente=DOCENTE[0], limite=6, horas_clase=2)
    mid = basedatos_filas("SELECT id FROM materias WHERE codigo='ÁRT 1'")[0]["id"]
    d, _ = entrar(*DOCENTE)
    r = d.get(f"/docente/materia/{mid}/reporte.xlsx")
    assert r.status_code == 200 and 'filename="asistencia__RT_1__.xlsx"' in r.headers["Content-Disposition"]


def test_migracion_base_muy_antigua(tmp_path):
    ruta = tmp_path / "muy_vieja.db"
    con = basedatos.sqlite3.connect(ruta)
    con.executescript("""
        CREATE TABLE materias (id INTEGER PRIMARY KEY AUTOINCREMENT, codigo TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL,
            grupo TEXT NOT NULL, docente_id INTEGER NOT NULL, limite INTEGER NOT NULL DEFAULT 6);
        CREATE TABLE inscripciones (estudiante_id INTEGER NOT NULL, materia_id INTEGER NOT NULL, UNIQUE (estudiante_id, materia_id));
        CREATE TABLE sesiones (id INTEGER PRIMARY KEY AUTOINCREMENT, materia_id INTEGER NOT NULL, inicio REAL NOT NULL,
            cierre REAL, secreto TEXT NOT NULL, intervalo INTEGER NOT NULL DEFAULT 30, activa INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE asistencias (id INTEGER PRIMARY KEY AUTOINCREMENT, sesion_id INTEGER NOT NULL, estudiante_id INTEGER NOT NULL,
            registro REAL NOT NULL, metodo TEXT NOT NULL, UNIQUE (sesion_id, estudiante_id));
        INSERT INTO materias (codigo, nombre, grupo, docente_id) VALUES ('M1','Materia','A',1);
        INSERT INTO sesiones (materia_id, inicio, secreto, activa) VALUES (1, 10, 'a', 1), (1, 20, 'b', 1);""")
    con.commit(); con.close()
    anterior = basedatos.RUTA
    basedatos.RUTA = str(ruta)
    try:
        basedatos.crear_tablas()
    finally:
        basedatos.RUTA = anterior
    con = basedatos.sqlite3.connect(ruta)
    assert con.execute("SELECT COUNT(*) FROM sesiones WHERE activa=1").fetchone()[0] == 1
    assert con.execute("SELECT horas_clase FROM materias").fetchone()[0] == 4
    for tabla, col in (("asistencias", "estado"), ("asistencias", "horas_falla"), ("inscripciones", "desde")):
        assert col in [f[1] for f in con.execute(f"PRAGMA table_info({tabla})")]
    con.close()


# ---------------- Tercera revisión ----------------
def test_codigo_con_espacios_o_guion_y_marca_ya_registrado():
    d, mid, sid = iniciar_clase_docente("SIS205")
    est, clave = estudiante_con_clave_de(mid, 3)
    e, _ = entrar(est, clave)
    secreto = basedatos_filas("SELECT secreto FROM sesiones WHERE id=?", (sid,))[0]["secreto"]
    esperar_codigo_estable()
    codigo = totp.codigo_en(secreto, 30, time.time())
    enviar(e, "/estudiante/registrar", codigo=f" {codigo[:3].lower()} - {codigo[3:]} ")
    html = e.get("/estudiante").get_data(as_text=True)
    assert "Asistencia exitosa" in html and "Ya registraste tu asistencia" in html
    enviar(d, f"/docente/clase/{sid}/cerrar")


def test_admin_no_reinicia_su_propia_clave_y_elimina_materia():
    a, _ = entrar(*ADMIN)
    uid = basedatos_filas("SELECT id FROM usuarios WHERE correo=?", (ADMIN[0],))[0]["id"]
    enviar(a, f"/admin/usuarios/{uid}/reiniciar")
    assert "Cambiar contraseña" in a.get("/admin").get_data(as_text=True)      # sigue con sesión
    assert entrar(*ADMIN)[1].status_code == 302                              # su clave no cambió
    a, _ = entrar(*ADMIN)
    enviar(a, "/admin/materias", codigo="BOR1", nombre="Para borrar", grupo="A", docente=DOCENTE[0], limite=6, horas_clase=4)
    mid = basedatos_filas("SELECT id FROM materias WHERE codigo='BOR1'")[0]["id"]
    est = basedatos_filas("SELECT correo FROM usuarios WHERE rol='estudiante' ORDER BY id LIMIT 2")
    enviar(a, f"/admin/materia/{mid}", accion="inscribir", correos=f"{est[0]['correo']};{est[1]['correo']}")
    assert len(basedatos_filas("SELECT 1 FROM inscripciones WHERE materia_id=?", (mid,))) == 2
    d, _ = entrar(*DOCENTE)
    r = enviar(d, "/docente/iniciar", materia_id=mid, intervalo=30)
    sid = int(r.headers["Location"].split("/")[-1])
    enviar(d, f"/docente/clase/{sid}/cerrar")
    a, _ = entrar(*ADMIN)
    enviar(a, f"/admin/materia/{mid}", accion="eliminar")
    for tabla, campo in (("materias", "id"), ("inscripciones", "materia_id"), ("sesiones", "materia_id")):
        assert not basedatos_filas(f"SELECT 1 FROM {tabla} WHERE {campo}=?", (mid,))


def test_importar_codigos_numericos_decimales(tmp_path):
    from openpyxl import Workbook
    libro = Workbook(); h = libro.worksheets[0]; h.title = "usuarios"
    h.append(["codigo", "nombre", "correo", "rol", "clave"])
    h.append([1094777.0, "Numérico Prueba", "numerico.prueba@unipamplona.edu.co", "estudiante", "Clave1234"])
    libro.create_sheet("materias").append(["codigo", "nombre", "grupo", "docente_correo"])
    libro.create_sheet("inscripciones").append(["estudiante_correo", "materia_codigo", "grupo"])
    libro.save(tmp_path / "num.xlsx")
    importar.importar(str(tmp_path / "num.xlsx"), str(tmp_path))
    assert basedatos_filas("SELECT codigo FROM usuarios WHERE correo='numerico.prueba@unipamplona.edu.co'")[0][0] == "1094777"
