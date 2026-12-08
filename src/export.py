from io import BytesIO
import pandas as pd


def generar_reporte_excel(data: dict, nombre_archivo: str = 'reporte_gestor_csp') -> bytes:
    """Genera un Excel con múltiples hojas, una por módulo.
    
    data: dict {nombre_hoja: DataFrame}
    Retorna bytes del archivo Excel.
    """
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine='openpyxl') as writer:
        for hoja, df in data.items():
            if df is None or df.empty:
                # Crear hoja vacía con encabezado
                df_vacio = pd.DataFrame()
                df_vacio.to_excel(writer, sheet_name=str(hoja)[:31], index=False)
                continue
            safe = df.copy()
            # Sanitizar strings que empiezan con =, +, -, @ (evitar fórmulas Excel)
            for c in safe.select_dtypes(include=['object', 'string']).columns:
                safe[c] = safe[c].map(
                    lambda v: "'" + str(v) if isinstance(v, str) and v.startswith(('=', '+', '-', '@')) else v
                )
            safe.to_excel(writer, sheet_name=str(hoja)[:31], index=False)
    return buf.getvalue()


def preparar_datos_reporte(v, b, ing, p, rec, prov, detalle_boleta, detalle_venta, start, end):
    """Prepara los datos filtrados por período para exportar a Excel.
    
    Retorna un dict {nombre_hoja: DataFrame} listo para escribir.
    """
    hojas = {}

    # Ventas filtradas por período
    if v is not None and not v.empty:
        vf = v.copy()
        vf['fecha'] = pd.to_datetime(vf['fecha'])
        vf = vf[(vf['fecha'] >= pd.Timestamp(start)) & (vf['fecha'] <= pd.Timestamp(end))]
        hojas['Ventas'] = vf
    else:
        hojas['Ventas'] = pd.DataFrame()

    # Compras (boletas) filtradas por período
    if b is not None and not b.empty:
        bf = b.copy()
        bf['fecha_emision'] = pd.to_datetime(bf['fecha_emision'])
        bf = bf[(bf['fecha_emision'] >= pd.Timestamp(start)) & (bf['fecha_emision'] <= pd.Timestamp(end))]
        hojas['Compras'] = bf
    else:
        hojas['Compras'] = pd.DataFrame()

    # Ingredientes (inventario actual)
    if ing is not None and not ing.empty:
        hojas['Inventario'] = ing.copy()
    else:
        hojas['Inventario'] = pd.DataFrame()

    # Recetas
    if rec is not None and not rec.empty:
        hojas['Recetas'] = rec.copy()
    else:
        hojas['Recetas'] = pd.DataFrame()

    # Proveedores
    if prov is not None and not prov.empty:
        hojas['Proveedores'] = prov.copy()
    else:
        hojas['Proveedores'] = pd.DataFrame()

    # Detalle de boletas
    if detalle_boleta is not None and not detalle_boleta.empty:
        hojas['Detalle_Boletas'] = detalle_boleta.copy()
    else:
        hojas['Detalle_Boletas'] = pd.DataFrame()

    # Detalle de ventas
    if detalle_venta is not None and not detalle_venta.empty:
        hojas['Detalle_Ventas'] = detalle_venta.copy()
    else:
        hojas['Detalle_Ventas'] = pd.DataFrame()

    # Rentabilidad (KPIs de productos)
    if p is not None and not p.empty:
        hojas['Rentabilidad'] = p.copy()
    else:
        hojas['Rentabilidad'] = pd.DataFrame()

    return hojas
