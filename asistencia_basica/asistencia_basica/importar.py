"""Carga usuarios, materias e inscripciones desde un Excel (simula la base de la universidad).

Uso:   py importar.py datos_simulados.xlsx
El Excel debe tener 3 hojas:
  usuarios       -> codigo, nombre, correo, rol, clave (opcional)
  materias       -> codigo, nombre, grupo, docente_correo, horas_clase (opcional), limite_horas (opcional)
  inscripciones  -> estudiante_correo, materia_codigo, grupo (obligatorio si la materia tiene varios grupos)
Si falta la clave, se genera una y se guarda en credenciales_generadas.csv
Se puede ejecutar varias veces: lo que ya existe se omite.
"""
# Carga de datos simulados: no figura como módulo en el cronograma; el equipo debe indicar quién la responde.

import csv
import re
import secrets
import sys

from openpyxl import load_workbook
from werkzeug.security import generate_password_hash

import basedatos
from configuracion import (DOMINIO, HORAS_CLASE_DEFECTO, LIMITE_HORAS_DEFECTO, METODO_CLAVE, ROLES)


def leer_hoja(libro, nombre):
    """Devuelve la hoja como lista de diccionarios (una fila = un diccionario)."""
    if nombre not in libro.sheetnames:
        sys.exit(f"El Excel no tiene la hoja \"{nombre}\". Debe tener las hojas: usuarios, materias, inscripciones.")
    filas = list(libro[nombre].iter_rows(values_only=True))
    columnas = [str(c).strip().lower() for c in filas[0]]
    datos = []
    for fila in filas[1:]:
        if all(c is None for c in fila):
            continue
        fila_nueva = {}
        for i in range(len(columnas)):
            valor = fila[i] if i < len(fila) else None
            if isinstance(valor, float) and valor.is_integer():
                valor = int(valor)               # Excel guarda 1094001 como 1094001.0
            fila_nueva[columnas[i]] = "" if valor is None else str(valor).strip()
        datos.append(fila_nueva)
    return datos


def clave_aleatoria():
    letras = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(letras) for _ in range(10))


def importar(ruta, carpeta_credenciales="."):
    basedatos.crear_tablas()
    libro = load_workbook(ruta, read_only=True, data_only=True)
    con = basedatos.conectar()
    resultado = {"usuarios": 0, "materias": 0, "inscripciones": 0, "omitidos": 0, "errores": []}
    credenciales = []

    for n, u in enumerate(leer_hoja(libro, "usuarios"), start=2):
        correo = u["correo"].lower()
        if not (u["codigo"] and u["nombre"] and correo):
            resultado["errores"].append(f"usuarios fila {n}: faltan datos")
        elif re.fullmatch(r"[a-z0-9._%+-]+@" + re.escape(DOMINIO), correo) is None:
            resultado["errores"].append(f"usuarios fila {n}: el correo debe ser @{DOMINIO}")
        elif u["rol"].lower() not in ROLES:
            resultado["errores"].append(f"usuarios fila {n}: rol inválido ({u['rol']})")
        elif con.execute("SELECT 1 FROM usuarios WHERE correo=? OR codigo=?", (correo, u["codigo"])).fetchone():
            resultado["omitidos"] += 1
        else:
            clave = u.get("clave", "")
            if not clave:
                clave = clave_aleatoria()
                credenciales.append((correo, clave))
            con.execute("INSERT INTO usuarios (codigo, nombre, correo, rol, clave_hash) VALUES (?,?,?,?,?)",
                        (u["codigo"], u["nombre"], correo, u["rol"].lower(),
                         generate_password_hash(clave, method=METODO_CLAVE)))
            resultado["usuarios"] += 1

    for n, m in enumerate(leer_hoja(libro, "materias"), start=2):
        docente = con.execute("SELECT id FROM usuarios WHERE correo=? AND rol='docente'",
                              (m["docente_correo"].lower(),)).fetchone()
        if docente is None:
            resultado["errores"].append(f"materias fila {n}: no existe el docente {m['docente_correo']}")
        elif not (m["codigo"] and m["nombre"] and m["grupo"]):
            resultado["errores"].append(f"materias fila {n}: faltan código, nombre o grupo")
        elif con.execute("SELECT 1 FROM materias WHERE codigo=? AND grupo=?", (m["codigo"], m["grupo"])).fetchone():
            resultado["omitidos"] += 1
        else:
            try:
                horas = int(float(m.get("horas_clase") or HORAS_CLASE_DEFECTO))
                limite = int(float(m.get("limite_horas") or LIMITE_HORAS_DEFECTO))
            except ValueError:
                resultado["errores"].append(f"materias fila {n}: horas_clase y limite_horas deben ser números")
                continue
            if horas < 1 or limite < 1:
                resultado["errores"].append(f"materias fila {n}: horas_clase y limite_horas deben ser mayores que 0")
                continue
            con.execute("INSERT INTO materias (codigo, nombre, grupo, docente_id, limite, horas_clase) VALUES (?,?,?,?,?,?)",
                        (m["codigo"], m["nombre"], m["grupo"], docente["id"], limite, horas))
            resultado["materias"] += 1

    for n, i in enumerate(leer_hoja(libro, "inscripciones"), start=2):
        est = con.execute("SELECT id FROM usuarios WHERE correo=? AND rol='estudiante'",
                          (i["estudiante_correo"].lower(),)).fetchone()
        grupo = i.get("grupo", "")
        if grupo:
            grupos = con.execute("SELECT id FROM materias WHERE codigo=? AND grupo=?",
                                 (i["materia_codigo"], grupo)).fetchall()
        else:
            grupos = con.execute("SELECT id FROM materias WHERE codigo=?", (i["materia_codigo"],)).fetchall()
        mat = grupos[0] if len(grupos) == 1 else None
        if len(grupos) > 1:
            resultado["errores"].append(f"inscripciones fila {n}: la materia {i['materia_codigo']} tiene varios grupos; indica el grupo")
        elif est is None or mat is None:
            resultado["errores"].append(f"inscripciones fila {n}: estudiante o materia no existe")
        elif con.execute("SELECT 1 FROM inscripciones WHERE estudiante_id=? AND materia_id=?",
                         (est["id"], mat["id"])).fetchone():
            resultado["omitidos"] += 1
        else:
            con.execute("INSERT INTO inscripciones (estudiante_id, materia_id) VALUES (?,?)",
                        (est["id"], mat["id"]))
            resultado["inscripciones"] += 1

    con.commit()
    con.close()
    if credenciales:
        with open(f"{carpeta_credenciales}/credenciales_generadas.csv", "w", newline="", encoding="utf-8") as f:
            escritor = csv.writer(f)
            escritor.writerow(["correo", "clave"])
            escritor.writerows(credenciales)
    resultado["credenciales"] = len(credenciales)
    return resultado


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Uso: py importar.py archivo.xlsx")
    r = importar(sys.argv[1])
    print(f"Usuarios nuevos: {r['usuarios']} | Materias nuevas: {r['materias']} | "
          f"Inscripciones nuevas: {r['inscripciones']} | Ya existían (omitidos): {r['omitidos']}")
    if r["credenciales"]:
        print(f"Se generaron {r['credenciales']} contraseñas en credenciales_generadas.csv (bórralo después de entregarlas).")
    for e in r["errores"]:
        print("ERROR:", e)
