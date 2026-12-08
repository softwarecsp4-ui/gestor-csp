"""Utilidades de período para los datos en memoria."""
import pandas as pd


def period(df,col,start,end):return df.loc[df[col].between(pd.Timestamp(start),pd.Timestamp(end))].copy()
