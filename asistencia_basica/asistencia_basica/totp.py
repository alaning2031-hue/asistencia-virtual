"""Código dinámico de un solo uso basado en el tiempo (versión simplificada de TOTP, RFC 6238).

Idea: el código se calcula con el secreto de la clase y el "contador de tiempo".
El contador sube 1 cada `intervalo` segundos, entonces el código cambia solo.
Docente y servidor calculan el mismo código porque usan el mismo secreto y la misma hora.
"""
# Módulo 1.3.2 Proyección Docente (TOTP) - Responsable (según el cronograma): Donny Javier López
# Pruebas funcionales de códigos dinámicos TOTP (1.4.1): Marialis Savet Morante Villamizar

import hashlib
import hmac
import time

# Letras y números sin los que se confunden (0, O, 1, I, L)
ALFABETO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
LARGO = 6


def codigo_en(secreto, intervalo, instante):
    """Calcula el código válido en un instante dado."""
    contador = int(instante // intervalo)            # sube 1 cada `intervalo` segundos
    firma = hmac.new(secreto.encode(), str(contador).encode(), hashlib.sha256).digest()
    numero = int.from_bytes(firma[:4], "big")        # 4 bytes de la firma -> un número
    texto = ""
    for _ in range(LARGO):                           # número -> 6 caracteres del alfabeto
        numero, resto = divmod(numero, len(ALFABETO))
        texto += ALFABETO[resto]
    return texto


def codigo_actual(secreto, intervalo):
    return codigo_en(secreto, intervalo, time.time())


def segundos_restantes(intervalo):
    return intervalo - int(time.time()) % intervalo


def formato_valido(codigo):
    return len(codigo) == LARGO and all(c in ALFABETO for c in codigo)


def verificar(secreto, intervalo, codigo, gracia=0):
    """True si el código es el vigente en este instante (RF03).
    gracia: segundos en los que todavía se acepta el código ANTERIOR justo después de cambiar.
    Sirve para el estudiante que terminó de escribir el código en el mismo momento en que cambió
    (la pantalla del docente también tarda 1 o 2 segundos en actualizarse)."""
    codigo = codigo.strip().upper()
    ahora = time.time()
    if hmac.compare_digest(codigo_en(secreto, intervalo, ahora), codigo):
        return True
    paso = ahora % intervalo                         # segundos desde el último cambio
    if gracia > 0 and paso < gracia:
        return hmac.compare_digest(codigo_en(secreto, intervalo, ahora - intervalo), codigo)
    return False
