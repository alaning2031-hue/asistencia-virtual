"""Deja la asistencia en cero: borra todas las clases y registros de asistencia.
NO borra usuarios, materias ni inscripciones.

Uso:   py reiniciar_asistencia.py
"""
# Módulo 1.3.6 Contingencia - Responsable (según el cronograma): Alan Yesid Beltrán

import basedatos

if __name__ == "__main__":
    respuesta = input("Se borrarán TODAS las clases y asistencias. Escribe SI para continuar: ")
    if respuesta.strip().upper() != "SI":
        raise SystemExit("Cancelado. No se borró nada.")
    basedatos.crear_tablas()
    con = basedatos.conectar()
    asistencias = con.execute("DELETE FROM asistencias").rowcount
    clases = con.execute("DELETE FROM sesiones").rowcount
    con.execute("DELETE FROM intentos")
    con.execute("DELETE FROM sqlite_sequence WHERE name IN ('asistencias', 'sesiones')")  # ids desde 1
    con.commit()
    con.close()
    print(f"Listo: se borraron {clases} clases y {asistencias} registros de asistencia.")
    print("Todos los estudiantes quedan con 0 horas de falla. Recarga la página web (botón Reload).")
