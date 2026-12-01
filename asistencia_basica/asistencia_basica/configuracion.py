"""Valores que se pueden cambiar sin tocar el resto del programa."""
# Parámetros de seguridad (1.3.7): Donny Javier López (según el cronograma)

import os

# Dominio del correo institucional (RF01)
DOMINIO = os.environ.get("DOMINIO_INSTITUCIONAL", "unipamplona.edu.co")

ROLES = ("estudiante", "docente", "admin")

# Seguridad del login (módulo 1.3.7)
MAX_INTENTOS = 5            # intentos fallidos seguidos permitidos
BLOQUEO_SEGUNDOS = 300      # cuánto dura el bloqueo (5 minutos)

# Código dinámico (RF02 y RF03)
DURACIONES = (20, 30, 45, 60)   # segundos que el docente puede elegir
DURACION_POR_DEFECTO = 30
GRACIA_SEGUNDOS = 8             # el código anterior se acepta 8 s más después de cambiar
                                # (el estudiante pudo estar terminando de escribirlo)
HORAS_CIERRE_AUTOMATICO = 1     # si el docente olvida cerrar la clase, se cierra sola
                                # cuando pasan (horas de la clase + 1) horas desde el inicio

# Puntualidad (minutos desde que el docente inicia la clase)
MINUTOS_TARDE = 15              # después de este tiempo, el estudiante queda como "Tarde"
MINUTOS_LIMITE_CODIGO = 30      # después de este tiempo el código ya no se acepta (solo marcado manual)
HORAS_FALLA_TARDE = 1           # horas de falla que se cuentan a quien llega "tarde" con el código

# Valores por defecto de una materia
HORAS_CLASE_DEFECTO = 4         # horas que dura cada clase
LIMITE_HORAS_DEFECTO = 6        # con este total de horas de falla se pierde la materia por inasistencia

# Diferencia con la hora universal: Colombia es UTC-5
DESFASE_HORAS = -5

# Cifrado de contraseñas: PBKDF2 con SHA-256 (viene con Python)
METODO_CLAVE = "pbkdf2:sha256:100000"
