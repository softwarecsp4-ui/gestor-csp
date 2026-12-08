import re
from html import escape
from io import BytesIO
import pandas as pd
import streamlit as st
RED='#B62F46'; GREY='#C8BEC2'

def clp(x):
    return 'N/D' if pd.isna(x) else '$'+f'{x:,.0f}'.replace(',', '.')

def pct(x):
    return 'N/D' if pd.isna(x) else f'{x:.1f}%'.replace('.', ',')
ICONS={
 'sales':'<path d="M3 17l6-6 4 4 8-9M15 6h6v6"/>',
 'wallet':'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M16 10h5v5h-5a2.5 2.5 0 010-5z"/>',
 'stock':'<path d="m12 3 9 5-9 5-9-5 9-5zm-9 5v8l9 5 9-5V8M12 13v8"/>',
 'target':'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
 'chart':'<path d="M4 3v17h17M8 15l4-5 4 3 4-7"/>',
 'alert':'<path d="M12 3 2 20h20L12 3zM12 9v5m0 3h.01"/>',
 'doc':'<path d="M6 3h9l4 4v14H6zM14 3v5h5M9 12h7m-7 4h7"/>',
}
def icon(kind):
    return '<span class="csp-kpi-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+ICONS.get(kind,ICONS['chart'])+'</svg></span>'
def heading(title,description,accion=None):
    """Título y subtítulo de la página. `accion` (opcional) dibuja botones a la derecha (Importar, Descargar…)."""
    html=f'<div class="csp-hero"><h1>{escape(title)}</h1><p>{escape(description)}</p></div>'
    if accion is None:
        st.markdown(html,unsafe_allow_html=True);return
    with st.container(key='csp_encabezado'):
        izq,der=st.columns([3,2],vertical_alignment='center')
        izq.markdown(html,unsafe_allow_html=True)
        with der,st.container(horizontal=True,horizontal_alignment='right'):accion()
def _md(texto):
    """Markdown mínimo (**negrita**, *cursiva*) a HTML seguro."""
    t=escape(str(texto))
    t=re.sub(r'\*\*(.+?)\*\*',r'<b>\1</b>',t)
    return re.sub(r'(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])',r'<i>\1</i>',t)
def subtitulo(texto):
    """Título de un formulario o panel (nivel bajo la sección)."""
    st.markdown(f'<div class="csp-sub">{_md(texto)}</div>',unsafe_allow_html=True)
def consejo(texto,titulo='Consejo'):
    """Recuadro de ayuda: una recomendación, no un error ni un estado."""
    st.markdown(f'<div class="csp-tip"><span class="csp-tip-ico" aria-hidden="true">💡</span><div><b class="csp-tip-t">{escape(titulo)}</b><p>{_md(texto)}</p></div></div>',unsafe_allow_html=True)
def vacio(texto):
    """Estado sin datos (no es error ni aviso): texto gris en un recuadro punteado."""
    st.markdown(f'<div class="csp-empty">{_md(texto)}</div>',unsafe_allow_html=True)
def section(title,description=''):
    st.markdown(f'<div class="csp-section"><div><h2>{escape(title)}</h2><p>{escape(description)}</p></div></div>',unsafe_allow_html=True)
def cards(items):
    parts=[]
    for item in items:
        name,value,note,style,*extra=item
        kind=extra[0] if extra else ('alert' if style in ('warn','bad') else 'chart')
        style=style if style in ('good','warn','bad') else ''
        nota=re.sub(r'(\d{2}-\d{2}-\d{4})',r'<span class="csp-nw">\1</span>',escape(str(note)))   # las fechas no se cortan
        parts.append(f'<div class="csp-kpi {style}"><div class="csp-kpi-top"><small>{escape(str(name))}</small>{icon(kind)}</div><strong>{escape(str(value))}</strong><span class="csp-note">{nota}</span></div>')
    st.markdown('<div class="csp-kpis">'+''.join(parts)+'</div>',unsafe_allow_html=True)
def chart(fig,height=320,leyenda_abajo=False):
    # Leyenda abajo y centrada en los gráficos de torta: arriba se monta sobre el anillo
    leyenda=dict(orientation='h',y=-0.08,x=0.5,xanchor='center',yanchor='top') if leyenda_abajo else dict(orientation='h',y=1.05,x=0)
    fig.update_layout(height=height,margin=dict(l=12,r=12,t=34 if not leyenda_abajo else 16,b=20 if not leyenda_abajo else 48),legend_title_text='',paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)',font=dict(color='#62575B',size=12,family='Arial, sans-serif'),legend=leyenda,hoverlabel=dict(bgcolor='white',font_color='#282326'),bargap=.29,separators=',.')
    fig.update_xaxes(showgrid=False,automargin=True,zeroline=False)
    fig.update_yaxes(gridcolor='#EEE8EA',automargin=True,zeroline=False)
    st.plotly_chart(fig,use_container_width=True,config={'displayModeBar':False,'responsive':True})
def table(df):
    if df.empty:st.info('No hay registros para mostrar.');return
    st.dataframe(df,hide_index=True,use_container_width=True)
def download(name,**frames):
    buf=BytesIO()
    with pd.ExcelWriter(buf,engine='openpyxl') as w:
        for sheet,frame in frames.items():
            safe=frame.copy()
            for c in safe.select_dtypes(include=['object','string']):safe[c]=safe[c].map(lambda v:"'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v)
            safe.to_excel(w,sheet_name=sheet[:31],index=False)
    st.download_button('Descargar informe',buf.getvalue(),file_name=name+'.xlsx',mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',key='dl_'+name,icon=':material/download:')
