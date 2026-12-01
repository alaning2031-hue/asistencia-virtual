"""Base de datos: SQLite con el módulo sqlite3 (viene incluido con Python)."""
# Estructura de la BD y validación del registro exacto (1.4.3): Donny Javier López (según el cronograma)
# Análisis de estructura de BD (1.1.3): Donny Javier López

import os
import sqlite3

from flask import g

# Archivo donde se guardan los datos. Se puede cambiar con la variable ASISTENCIA_DB.
RUTA = os.environ.get("ASISTENCIA_DB", "asistencia.db")

TABLAS = """
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT UNIQUE NOT NULL,
    nombre TEXT NOT NULL,
    correo TEXT UNIQUE NOT NULL,
    rol TEXT NOT NULL,              -- estudiante, docente o admin
    clave_hash TEXT NOT NULL,       -- la contraseña NUNCA se guarda en texto
    token_sesion TEXT,              -- sirve para permitir una sola sesión por usuario
    activo INTEGER NOT NULL DEFAULT 1,
    debe_cambiar INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS materias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT NOT NULL,
    nombre TEXT NOT NULL,
    grupo TEXT NOT NULL,
    docente_id INTEGER NOT NULL REFERENCES usuarios(id),
    limite INTEGER NOT NULL DEFAULT 6,     -- horas de falla con las que se pierde la materia
    horas_clase INTEGER NOT NULL DEFAULT 4, -- duración de cada clase en horas
    UNIQUE (codigo, grupo)                  -- una misma materia puede tener varios grupos
);
CREATE TABLE IF NOT EXISTS inscripciones (
    estudiante_id INTEGER NOT NULL REFERENCES usuarios(id),
    materia_id INTEGER NOT NULL REFERENCES materias(id),
    desde REAL NOT NULL DEFAULT 0,   -- cuándo lo inscribieron: las clases que terminaron antes no le cuentan
    UNIQUE (estudiante_id, materia_id)
);
CREATE TABLE IF NOT EXISTS sesiones (          -- una clase en la que se toma asistencia
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    materia_id INTEGER NOT NULL REFERENCES materias(id),
    inicio REAL NOT NULL,                      -- instante en segundos (time.time())
    cierre REAL,
    secreto TEXT NOT NULL,                     -- con él se calcula el código dinámico
    intervalo INTEGER NOT NULL DEFAULT 30,     -- cada cuántos segundos cambia el código
    activa INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS asistencias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sesion_id INTEGER NOT NULL REFERENCES sesiones(id),
    estudiante_id INTEGER NOT NULL REFERENCES usuarios(id),
    registro REAL NOT NULL,
    metodo TEXT NOT NULL,                      -- codigo o manual
    estado TEXT NOT NULL DEFAULT 'puntual',    -- puntual o tarde
    horas_falla REAL NOT NULL DEFAULT 0,       -- horas de la clase que se le cuentan como falla
    UNIQUE (sesion_id, estudiante_id)          -- no se puede registrar dos veces
);
CREATE TABLE IF NOT EXISTS intentos (          -- inicios de sesión fallidos
    correo TEXT NOT NULL,
    momento REAL NOT NULL
);
-- Solo puede haber UNA clase en curso por materia (evita duplicados si el docente da doble clic)
CREATE UNIQUE INDEX IF NOT EXISTS una_clase_activa ON sesiones(materia_id) WHERE activa = 1;
CREATE INDEX IF NOT EXISTS sesiones_materia ON sesiones(materia_id);
CREATE INDEX IF NOT EXISTS asistencias_estudiante ON asistencias(estudiante_id);
CREATE INDEX IF NOT EXISTS intentos_correo ON intentos(correo);
"""


def conectar():
    """Abre una conexión nueva. timeout=30: si otra persona está escribiendo, espera."""
    con = sqlite3.connect(RUTA, timeout=30)
    con.row_factory = sqlite3.Row          # permite usar fila["nombre"]
    con.execute("PRAGMA journal_mode=WAL")  # permite leer mientras otro escribe
    return con


def _codigo_materia_unico(con):
    """True si la tabla materias es de la versión anterior (código único sin importar el grupo)."""
    for indice in con.execute("PRAGMA index_list(materias)"):
        if indice["unique"]:
            columnas = [c["name"] for c in con.execute(f"PRAGMA index_info('{indice['name']}')")]
            if columnas == ["codigo"]:
                return True
    return False


def crear_tablas():
    """Crea las tablas que falten y actualiza una base de una versión anterior.
    Todo va en UNA transacción exclusiva: si el hosting abre varios procesos a la vez,
    solo uno hace los cambios y los demás esperan (no se pisan)."""
    con = conectar()
    con.isolation_level = None                     # las transacciones se manejan a mano
    con.execute("PRAGMA legacy_alter_table=ON")    # al renombrar, las otras tablas siguen apuntando a "materias"
    con.execute("BEGIN IMMEDIATE")
    try:
        existe = lambda tabla: con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tabla,)).fetchone() is not None
        columnas = lambda tabla: [f["name"] for f in con.execute(f"PRAGMA table_info({tabla})")]

        # Versión anterior: materias.codigo era único y no permitía dos grupos de la misma materia
        if existe("materias") and _codigo_materia_unico(con):
            horas = "horas_clase" if "horas_clase" in columnas("materias") else "4"
            con.execute("ALTER TABLE materias RENAME TO materias_vieja")
            con.execute("""CREATE TABLE materias (
                id INTEGER PRIMARY KEY AUTOINCREMENT, codigo TEXT NOT NULL, nombre TEXT NOT NULL,
                grupo TEXT NOT NULL, docente_id INTEGER NOT NULL REFERENCES usuarios(id),
                limite INTEGER NOT NULL DEFAULT 6, horas_clase INTEGER NOT NULL DEFAULT 4,
                UNIQUE (codigo, grupo))""")
            con.execute(f"""INSERT INTO materias (id, codigo, nombre, grupo, docente_id, limite, horas_clase)
                            SELECT id, codigo, nombre, grupo, docente_id, limite, {horas} FROM materias_vieja""")
            con.execute("DROP TABLE materias_vieja")
        # Columnas nuevas que no tenían las versiones anteriores
        if existe("asistencias"):
            if "estado" not in columnas("asistencias"):
                con.execute("ALTER TABLE asistencias ADD COLUMN estado TEXT NOT NULL DEFAULT 'puntual'")
            if "horas_falla" not in columnas("asistencias"):
                con.execute("ALTER TABLE asistencias ADD COLUMN horas_falla REAL NOT NULL DEFAULT 0")
        if existe("inscripciones") and "desde" not in columnas("inscripciones"):
            con.execute("ALTER TABLE inscripciones ADD COLUMN desde REAL NOT NULL DEFAULT 0")
        if existe("materias") and "horas_clase" not in columnas("materias"):
            con.execute("ALTER TABLE materias ADD COLUMN horas_clase INTEGER NOT NULL DEFAULT 4")
        # Si hay dos clases abiertas de la misma materia (versión anterior), se cierran las más viejas
        if existe("sesiones"):
            con.execute("""UPDATE sesiones SET activa=0, cierre=inicio WHERE activa=1 AND id NOT IN
                           (SELECT MAX(id) FROM sesiones WHERE activa=1 GROUP BY materia_id)""")
            con.execute("UPDATE sesiones SET cierre=inicio WHERE activa=0 AND cierre IS NULL")
        # Tablas e índices que falten
        for instruccion in TABLAS.split(";"):
            if instruccion.strip():
                con.execute(instruccion)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


# ---- Funciones cortas para usar en las rutas (una conexión por petición) ----
def abrir():
    if "db" not in g:
        g.db = conectar()
    return g.db


def cerrar(error=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def buscar(sql, datos=()):
    """Devuelve todas las filas de un SELECT."""
    return abrir().execute(sql, datos).fetchall()


def buscar_uno(sql, datos=()):
    """Devuelve la primera fila de un SELECT (o None)."""
    return abrir().execute(sql, datos).fetchone()


def ejecutar(sql, datos=()):
    """Ejecuta un INSERT, UPDATE o DELETE y guarda el cambio."""
    con = abrir()
    cursor = con.execute(sql, datos)
    con.commit()
    return cursor
