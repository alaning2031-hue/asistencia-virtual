"""Reporte de asistencia en Excel con formato (colores, bordes, encabezado institucional).
Lo usa la ruta /docente/materia/<id>/reporte.xlsx de app.py
"""
# Módulo 1.3.4 Reportes - Responsable (según el cronograma): Andy Gabriel Rivera Calderón

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

# Colores del sistema (los mismos del escudo y de la página)
AZUL = "111446"
DORADO = "F7A615"
GRIS_CLARO = "F3F4F8"
BLANCO = "FFFFFF"
# Colores de cada resultado: (relleno, letra)
COLORES = {
    "Presente": ("C6EFCE", "006100"),
    "Tarde": ("FFEB9C", "9C5700"),
    "Ausente": ("FFC7CE", "9C0006"),
    "No inscrito": ("EDEDED", "7F7F7F"),
    "Normal": ("C6EFCE", "006100"),
    "En riesgo": ("FFEB9C", "9C5700"),
    "PIERDE POR INASISTENCIA": ("FFC7CE", "9C0006"),
}

LINEA = Side(style="thin", color="C9CCDD")
BORDE = Border(left=LINEA, right=LINEA, top=LINEA, bottom=LINEA)
CENTRO = Alignment(horizontal="center", vertical="center", wrap_text=True)
IZQUIERDA = Alignment(horizontal="left", vertical="center")


def relleno(color):
    return PatternFill("solid", fgColor=color)


def titulo(hoja, fila, texto, columnas, tamano=12, fondo=AZUL, color=BLANCO, alto=24):
    """Escribe un texto en una fila combinada de lado a lado."""
    hoja.merge_cells(start_row=fila, start_column=1, end_row=fila, end_column=columnas)
    celda = hoja.cell(row=fila, column=1, value=texto)
    celda.font = Font(bold=True, size=tamano, color=color)
    celda.fill = relleno(fondo)
    celda.alignment = CENTRO
    for c in range(2, columnas + 1):
        hoja.cell(row=fila, column=c).fill = relleno(fondo)
    hoja.row_dimensions[fila].height = alto


def dato(hoja, fila, etiqueta, valor):
    """Fila de información: 'Materia:  SIS301 ...'"""
    a = hoja.cell(row=fila, column=1, value=etiqueta)
    a.font = Font(bold=True, color=AZUL)
    b = hoja.cell(row=fila, column=2, value=valor)
    b.alignment = IZQUIERDA


def encabezado_tabla(hoja, fila, nombres):
    for i, nombre in enumerate(nombres, start=1):
        celda = hoja.cell(row=fila, column=i, value=nombre)
        celda.font = Font(bold=True, color=BLANCO)
        celda.fill = relleno(AZUL)
        celda.alignment = CENTRO
        celda.border = BORDE
    hoja.row_dimensions[fila].height = 36


def crear_excel(materia, docente, clases, tabla, generado, hora_local):
    """materia: fila de la materia | docente: nombre | clases: clases cerradas
    tabla: [encabezados] + filas (la misma que se usa para el CSV) | generado: texto de fecha y hora."""
    libro = Workbook()
    hoja = libro.worksheets[0]               # la hoja que trae el libro nuevo
    hoja.title = "Asistencia"
    encabezados, filas = tabla[0], tabla[1:]
    columnas = len(encabezados)
    n_clases = len(clases)
    primera_clase = 4                      # columnas 1-3: código, nombre, correo (en Excel se cuenta desde 1)
    i_clase = primera_clase - 1            # en las listas de Python se cuenta desde 0
    i_porcentaje = i_clase + n_clases + 3  # posición de "% Asistencia" en cada fila
    col_estado = columnas                  # la última columna es el estado

    # ---- Encabezado institucional ----
    titulo(hoja, 1, "UNIVERSIDAD DE PAMPLONA", columnas, tamano=16, alto=30)
    titulo(hoja, 2, "Reporte de asistencia - Sistema de Asistencia Virtual", columnas,
           tamano=11, fondo=DORADO, color=AZUL, alto=20)
    dato(hoja, 4, "Materia:", f"{materia['codigo']} - {materia['nombre']} (grupo {materia['grupo']})")
    dato(hoja, 5, "Docente:", docente)
    dato(hoja, 6, "Reglas:", f"Cada clase dura {materia['horas_clase']} h. Con {materia['limite']} horas de falla "
                             "se pierde la materia por inasistencia.")
    dato(hoja, 7, "Clases dictadas:", n_clases)
    dato(hoja, 8, "Generado:", generado)
    for f in range(4, 9):
        hoja.merge_cells(start_row=f, start_column=2, end_row=f, end_column=max(2, columnas))

    # ---- Tabla principal ----
    fila_encabezado = 10
    encabezado_tabla(hoja, fila_encabezado, encabezados)
    for i, valores in enumerate(filas):
        f = fila_encabezado + 1 + i
        fondo = GRIS_CLARO if i % 2 else BLANCO           # filas intercaladas
        for c, valor in enumerate(valores, start=1):
            celda = hoja.cell(row=f, column=c, value=valor)
            celda.border = BORDE
            celda.fill = relleno(fondo)
            celda.alignment = IZQUIERDA if c <= 3 else CENTRO
            if valor in COLORES and (primera_clase <= c < primera_clase + n_clases or c == col_estado):
                fondo_resultado, letra = COLORES[valor]
                celda.fill = relleno(fondo_resultado)
                celda.font = Font(color=letra, bold=(c == col_estado))
        # % de asistencia como número con símbolo de porcentaje
        hoja.cell(row=f, column=primera_clase + n_clases + 3).number_format = '0.0"%"'

    ultima = fila_encabezado + len(filas)
    if not filas:
        titulo(hoja, fila_encabezado + 1, "La materia no tiene estudiantes inscritos.", columnas,
               tamano=11, fondo=GRIS_CLARO, color=AZUL)
        ultima += 1
    if filas:
        hoja.auto_filter.ref = f"A{fila_encabezado}:{get_column_letter(columnas)}{ultima}"

    # ---- Resumen al final ----
    f = ultima + 2
    titulo(hoja, f, "Resumen", min(columnas, 4), tamano=11, alto=20)
    total = len(filas)
    promedio = round(sum(v[i_porcentaje] for v in filas) / total, 1) if total and n_clases else 0
    riesgo = sum(1 for v in filas if v[-1] == "En riesgo")
    pierden = sum(1 for v in filas if v[-1] == "PIERDE POR INASISTENCIA")
    for k, (etiqueta, valor) in enumerate([("Estudiantes inscritos", total),
                                           ("Asistencia promedio", f"{promedio}%"),
                                           ("En riesgo", riesgo),
                                           ("Pierden por inasistencia", pierden)], start=1):
        dato(hoja, f + k, etiqueta, valor)
        hoja.cell(row=f + k, column=2).alignment = Alignment(horizontal="center")
    # Leyenda de colores
    f += 6
    hoja.cell(row=f, column=1, value="Convenciones:").font = Font(bold=True, color=AZUL)
    for k, texto in enumerate(["Presente", "Tarde", "Ausente", "No inscrito"], start=2):
        celda = hoja.cell(row=f, column=k, value=texto)
        fondo_resultado, letra = COLORES[texto]
        celda.fill = relleno(fondo_resultado)
        celda.font = Font(color=letra, bold=True)
        celda.alignment = CENTRO
        celda.border = BORDE

    # ---- Anchos, inmovilizar paneles e impresión ----
    anchos = {1: 24, 2: 30, 3: 36}
    for c in range(1, columnas + 1):
        hoja.column_dimensions[get_column_letter(c)].width = anchos.get(c, 13)
    hoja.column_dimensions[get_column_letter(col_estado)].width = 26
    hoja.freeze_panes = f"{get_column_letter(primera_clase)}{fila_encabezado + 1}"  # código y nombre siempre visibles
    hoja.page_setup.orientation = "landscape"
    hoja.page_setup.fitToWidth = 1
    hoja.page_setup.fitToHeight = 0
    # Ajustar a una página de ancho al imprimir
    hoja.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    hoja.print_title_rows = f"{fila_encabezado}:{fila_encabezado}"
    hoja.sheet_view.showGridLines = False

    # ---- Segunda hoja: resumen por clase ----
    hoja2 = libro.create_sheet("Clases")
    titulo(hoja2, 1, f"Clases de {materia['nombre']} (grupo {materia['grupo']})", 8, tamano=13, alto=26)
    encabezado_tabla(hoja2, 3, ["#", "Fecha", "Inicio", "Cierre", "Presentes", "Tardes", "Ausentes", "% Asistencia"])
    for n, clase in enumerate(clases):
        columna = [v[i_clase + n] for v in filas]
        presentes, tardes = columna.count("Presente"), columna.count("Tarde")
        ausentes = columna.count("Ausente")
        inscritos = presentes + tardes + ausentes        # los "No inscrito" no cuentan
        porcentaje = round(100 * (presentes + tardes) / inscritos, 1) if inscritos else 0
        cierre = hora_local(clase["cierre"]).strftime("%H:%M") if clase["cierre"] else ""
        valores = [n + 1, hora_local(clase["inicio"]).strftime("%d/%m/%Y"),
                   hora_local(clase["inicio"]).strftime("%H:%M"), cierre, presentes, tardes, ausentes, porcentaje]
        for c, valor in enumerate(valores, start=1):
            celda = hoja2.cell(row=4 + n, column=c, value=valor)
            celda.border = BORDE
            celda.alignment = CENTRO
            celda.fill = relleno(GRIS_CLARO if n % 2 else BLANCO)
        hoja2.cell(row=4 + n, column=8).number_format = '0.0"%"'
    if not clases:
        titulo(hoja2, 4, "Aún no hay clases cerradas.", 8, tamano=11, fondo=GRIS_CLARO, color=AZUL)
    for c, ancho in enumerate([6, 13, 10, 10, 12, 10, 11, 14], start=1):
        hoja2.column_dimensions[get_column_letter(c)].width = ancho
    hoja2.freeze_panes = "A4"
    hoja2.sheet_view.showGridLines = False

    archivo = io.BytesIO()
    libro.save(archivo)
    return archivo.getvalue()
