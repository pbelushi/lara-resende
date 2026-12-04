"""Transmissão observada do juro para a inflação no Brasil (2004–2026) e comparação com P1, P2 e P3.

Três peças, todas com os dados já em data/ (sem rede):

A) Projeções locais (Jordà, 2005), mensais, 2004–2026. O choque de política é o resíduo de uma regra para a
   variação mensal da meta Selic, com informação até t−1 (desvio do Focus em relação à meta, inflação 12 meses
   menos a meta, hiato, câmbio, dólar global e três defasagens da própria variação), à maneira de Romer e Romer
   (2004). Respostas a um choque de +1 p.p.: Selic, nível do IPCA e dos preços livres, IPCA 12 meses, Focus 12
   meses, hiato, câmbio e dívida bruta. Versões dependentes de estado: dívida bruta acima da mediana e
   expectativas desancoradas (Focus mais de 1 p.p. acima da meta).
B) Curva de Phillips trimestral, 2002–2026, na forma do modelo: π − π^e = b1 (π(−1) − π^e) + b2 h(−1) + b3 Δe12
   (+ γ · pressão fiscal). P1 e P2 diferem só em b2 (0,15 e 0,025); P3 impõe b1 = 0 e põe a pressão fiscal no
   lugar da inércia. Testes de restrição, ajuste dentro e fora da amostra e b2 em janelas móveis.
C) Respostas do modelo: a trilha de Selic que se segue ao choque empírico (A) entra no modelo como trilha exógena,
   em cada especificação e em cada λ (diagonal, fixo); compara-se a resposta do IPCA 12 meses simulada com a
   estimada, ponderando pelo erro-padrão. Duas versões: câmbio endógeno (o modelo gera o canal cambial) e câmbio
   na trilha estimada (isola o lado da inflação).

Uso: python -m src.transmissao_observada
"""
from __future__ import annotations

import copy
import json

import numpy as np
import pandas as pd
import statsmodels.api as sm
import yaml

from . import dados, modelo, varredura
from . import recessivo as R
from .credibilidades_separadas import RAIZ
from .estimacao import SERIES_EST

SAIDA = RAIZ / "outputs" / "v2_2" / "transmissao_observada"
RAW, PROC = dados.RAW, dados.PROC
H_MAX = 36  # meses
INICIO = "2004-01-01"


# ---------------------------------------------------------------------------------------------- dados

def painel_mensal() -> pd.DataFrame:
    s = {k: dados.baixar_sgs(cod, INICIO, offline=True) for k, (cod, _, _) in SERIES_EST.items()}
    m = pd.DataFrame(index=pd.date_range(INICIO, s["ipca_m"].index.max(), freq="MS"))
    for k in ("ipca_m", "ipca_livres_m", "cambio_m", "icbr"):
        m[k] = s[k].resample("MS").last()
    for k in ("ipca", "ipca_livres"):
        m[f"p_{k}"] = 100 * np.log((1 + m[f"{k}_m"] / 100).cumprod())
    m["pi_m"] = m["ipca_m"]
    m["ipca12"] = (np.exp((m["p_ipca"] - m["p_ipca"].shift(12)) / 100) - 1) * 100
    m["e"] = 100 * np.log(m["cambio_m"])
    m["de"] = m["e"].diff()
    m["selic"] = s["meta_selic"].resample("MS").last()
    m["dselic"] = m["selic"].diff()
    meta = s["meta_inflacao"].groupby(s["meta_inflacao"].index.year).last()
    frac = (m.index.month - 1) / 12
    m["meta_12m"] = [(1 - f) * meta.get(a, np.nan) + f * meta.get(a + 1, meta.get(a, np.nan))
                     for a, f in zip(m.index.year, frac)]
    m["meta_ano"] = [meta.get(a, np.nan) for a in m.index.year]
    focus = pd.read_csv(RAW / "focus_ipca12m.csv", index_col=0, parse_dates=True).iloc[:, 0]
    m["pi_e"] = focus.resample("MS").mean()
    m["desvio_focus"] = m["pi_e"] - m["meta_12m"]
    tri = pd.read_csv(PROC / "trimestral.csv", index_col=0, parse_dates=True)
    h = tri["h"].dropna()
    h.index = h.index.to_period("Q").to_timestamp(how="start") + pd.DateOffset(months=1)
    m["hiato"] = h.reindex(m.index.union(h.index)).interpolate("time").reindex(m.index)
    novo = pd.read_csv(RAW / "fred_DTWEXBGS.csv", index_col=0, parse_dates=True).iloc[:, 0]
    velho = pd.read_csv(RAW / "fred_DTWEXB.csv", index_col=0, parse_dates=True).iloc[:, 0]
    novo_m = pd.to_numeric(novo, errors="coerce").resample("MS").mean()
    velho_m = pd.to_numeric(velho, errors="coerce").resample("MS").mean()
    base = novo_m.dropna().index.min()
    encad = pd.concat([velho_m[velho_m.index < base] * novo_m.loc[base] / velho_m.loc[base], novo_m.loc[base:]])
    m["dolar"] = 100 * np.log(encad).reindex(m.index)
    m["ddolar"] = m["dolar"].diff()
    m["dicbr"] = 100 * np.log(m["icbr"]).diff()
    dbgg = dados.baixar_sgs(13762, "2006-01-01", offline=True)
    m["dbgg"] = dbgg.resample("MS").last().reindex(m.index)
    m["d2020"] = (m.index.year == 2020).astype(float)
    return m


# ---------------------------------------------------------------------------------------------- A) choque e LP

def choque_politica(m: pd.DataFrame, contemporaneo: bool = True) -> pd.Series:
    """Resíduo da regra. contemporaneo=True acrescenta a informação disponível no próprio mês da reunião: Focus do
    mês e sua revisão, inflação 12 meses divulgada no mês (referente a t−1), hiato interpolado, commodities e dólar
    global do mês (exógenos ao juro doméstico). O câmbio do mês fica de fora, porque reage ao próprio choque."""
    X = pd.DataFrame({"c": 1.0,
                      **{f"ds_l{k}": m["dselic"].shift(k) for k in (1, 2, 3)},
                      "desvio_focus_l1": m["desvio_focus"].shift(1),
                      "infl_gap_l1": (m["ipca12"] - m["meta_ano"]).shift(1),
                      "hiato_l1": m["hiato"].shift(1),
                      "de_l1": m["de"].shift(1), "ddolar_l1": m["ddolar"].shift(1),
                      "dicbr_l1": m["dicbr"].shift(1)}, index=m.index)
    if contemporaneo:
        X["desvio_focus"] = m["desvio_focus"]
        X["revisao_focus"] = m["pi_e"].diff()
        X["hiato"] = m["hiato"]
        X["ddolar"] = m["ddolar"]
        X["dicbr"] = m["dicbr"]
        X["pi_m_l1"] = m["pi_m"].shift(1)
    d = pd.concat([m["dselic"], X], axis=1).dropna()
    r = sm.OLS(d["dselic"], d.drop(columns="dselic")).fit()
    choque = r.resid.rename("choque")
    choque.attrs["r2"] = float(r.rsquared)
    choque.attrs["params"] = {k: float(v) for k, v in r.params.items()}
    return choque


def controles(m: pd.DataFrame) -> pd.DataFrame:
    X = pd.DataFrame({f"pi_l{k}": m["pi_m"].shift(k) for k in range(1, 13)}, index=m.index)
    for k in (1, 2, 3):
        X[f"ds_l{k}"] = m["dselic"].shift(k)
    for c in ("hiato", "desvio_focus", "de", "ddolar", "dicbr"):
        X[f"{c}_l1"] = m[c].shift(1)
    X["d2020"] = m["d2020"]
    return X


def lp(m: pd.DataFrame, choque: pd.Series, y: str, estado: pd.Series | None = None, H: int = H_MAX,
       excluir_2020: bool = False) -> pd.DataFrame:
    X0 = controles(m)
    linhas = []
    for h in range(H + 1):
        dep = (m[y].shift(-h) - m[y].shift(1)).rename("dep")
        X = X0.copy()
        if y in ("selic", "pi_e", "dbgg"):          # nível defasado; preço, câmbio e hiato já estão nos controles
            X[f"{y}_l1"] = m[y].shift(1)
        elif y == "p_ipca_livres":
            X["dlivres_l1"] = m[y].shift(1) - m[y].shift(2)
        if estado is None:
            X["choque"] = choque
            cols = ["choque"]
        else:
            X["choque_alto"] = choque * estado
            X["choque_baixo"] = choque * (1 - estado)
            X["estado"] = estado
            cols = ["choque_alto", "choque_baixo"]
        d = pd.concat([dep, X], axis=1).dropna()
        if excluir_2020:
            d = d[d.index.year != 2020].drop(columns="d2020")
        d = d.loc[:, d.std() > 0].assign(c=1.0)
        r = sm.OLS(d["dep"], d.drop(columns="dep")).fit(cov_type="HAC", cov_kwds={"maxlags": h + 1})
        for c in cols:
            linhas.append({"h": h, "var": y, "coef": c, "b": float(r.params[c]), "se": float(r.bse[c]),
                           "n": int(r.nobs)})
    return pd.DataFrame(linhas)


# ---------------------------------------------------------------------------------------------- B) Phillips

def phillips(excluir_2020: bool = True) -> dict:
    t = pd.read_csv(PROC / "trimestral.csv", index_col=0, parse_dates=True)
    t["fiscal_dlsp4"] = t["dlsp"].diff(4)            # variação da dívida líquida em 4 trimestres
    t["fiscal_def"] = -t["s_spc"]                    # déficit primário (% do PIB)
    d = pd.DataFrame({"y": t["ipca12"] - t["pi_e"], "inercia": t["ipca12"].shift(1) - t["pi_e"],
                      "hiato": t["h"].shift(1), "cambio": t["de12"],
                      "fiscal_dlsp4": t["fiscal_dlsp4"].shift(1), "fiscal_def": t["fiscal_def"].shift(1),
                      "pi": t["ipca12"], "pi_l1": t["ipca12"].shift(1), "pi_e": t["pi_e"]}).loc["2002-01-01":]
    if excluir_2020:
        d = d[d.index.year != 2020]
    d = d.dropna()

    def ols(cols, y="y", dd=None, const=False):
        dd = d if dd is None else dd
        X = dd[cols].assign(c=1.0) if const else dd[cols]
        return sm.OLS(dd[y], X).fit(cov_type="HAC", cov_kwds={"maxlags": 4})

    out = {"n": len(d), "inicio": str(d.index.min().date()), "fim": str(d.index.max().date())}
    r_mod = ols(["inercia", "hiato", "cambio"])
    out["forma_modelo"] = {k: [float(r_mod.params[k]), float(r_mod.bse[k])] for k in r_mod.params.index}
    out["b2_teste"] = {f"H0_b2={v}": float(r_mod.t_test(f"hiato = {v}").pvalue) for v in (0.15, 0.025, 0.0)}
    r_fis = ols(["inercia", "hiato", "cambio", "fiscal_dlsp4", "fiscal_def"])
    out["com_fiscal"] = {k: [float(r_fis.params[k]), float(r_fis.bse[k])] for k in r_fis.params.index}
    r_p3 = ols(["hiato", "cambio", "fiscal_dlsp4", "fiscal_def"])
    out["forma_p3"] = {k: [float(r_p3.params[k]), float(r_p3.bse[k])] for k in r_p3.params.index}
    out["p_inercia_zero"] = float(r_fis.t_test("inercia = 0").pvalue)
    out["p_fiscal_zero"] = float(r_fis.f_test("fiscal_dlsp4 = 0, fiscal_def = 0").pvalue)
    # irrestrita: π = c + a π(−1) + e π^e + ...; testa a + e = 1
    r_u = ols(["pi_l1", "pi_e", "hiato", "cambio"], y="pi", const=True)
    out["irrestrita"] = {k: [float(r_u.params[k]), float(r_u.bse[k])] for k in r_u.params.index}
    out["p_soma_1"] = float(r_u.t_test("pi_l1 + pi_e = 1").pvalue)

    # ajuste: P1/P2 com b2 fixo (b1, b3 estimados); P3 com b1 = 0 (b2, b3, γ estimados)
    def fixo(b2):
        dd = d.assign(yy=d["y"] - b2 * d["hiato"])
        return sm.OLS(dd["yy"], dd[["inercia", "cambio"]]).fit()
    fits = {"P1 (b2 = 0,15)": fixo(0.15), "P2 (b2 = 0,025)": fixo(0.025),
            "P3 (sem inércia, com fiscal)": sm.OLS(d["y"], d[["hiato", "cambio", "fiscal_dlsp4", "fiscal_def"]]).fit(),
            "P3 estrita (b1 = 0, b2 = 0,025, sem fiscal)": None}
    dd = d.assign(yy=d["y"] - 0.025 * d["hiato"])
    fits["P3 estrita (b1 = 0, b2 = 0,025, sem fiscal)"] = sm.OLS(dd["yy"], dd[["cambio"]]).fit()
    out["ajuste"] = {k: {"rmse": float(np.sqrt(np.mean(r.resid ** 2))), "bic": float(r.bic),
                         "params": {c: float(v) for c, v in r.params.items()}} for k, r in fits.items()}

    # fora da amostra: janela crescente a partir de 2012, previsão um passo à frente de π − π^e
    regras = {"P1 (b2 = 0,15)": ("fixo", 0.15, ["inercia", "cambio"]),
              "P2 (b2 = 0,025)": ("fixo", 0.025, ["inercia", "cambio"]),
              "P2 estimada (b2 livre)": ("livre", None, ["inercia", "hiato", "cambio"]),
              "P3 (sem inércia, com fiscal)": ("livre", None, ["hiato", "cambio", "fiscal_dlsp4", "fiscal_def"])}
    erros = {k: [] for k in regras}
    datas = d.index[d.index >= "2012-01-01"]
    for dt in datas:
        tr, te = d[d.index < dt], d.loc[[dt]]
        for k, (tipo, b2, cols) in regras.items():
            yy = tr["y"] - (b2 * tr["hiato"] if tipo == "fixo" else 0)
            r = sm.OLS(yy, tr[cols]).fit()
            prev = float((te[cols] @ r.params).iloc[0]) + (b2 * float(te["hiato"].iloc[0]) if tipo == "fixo" else 0)
            erros[k].append(float(te["y"].iloc[0]) - prev)
    out["fora_amostra_rmse"] = {k: float(np.sqrt(np.mean(np.square(v)))) for k, v in erros.items()}
    out["fora_amostra_n"] = len(datas)

    # b2 e b1 em janelas móveis de 40 trimestres
    mov = []
    for fim in range(40, len(d) + 1, 2):
        w = d.iloc[fim - 40:fim]
        r = sm.OLS(w["y"], w[["inercia", "hiato", "cambio"]]).fit(cov_type="HAC", cov_kwds={"maxlags": 4})
        mov.append({"fim": str(w.index[-1].date()), "b1": float(r.params["inercia"]), "b2": float(r.params["hiato"]),
                    "b2_se": float(r.bse["hiato"]), "b3": float(r.params["cambio"])})
    out["janelas_moveis"] = mov
    return out


# ---------------------------------------------------------------------------------------------- C) modelo

def irf_modelo(trilha_i_q: np.ndarray, trilha_de_q: np.ndarray | None, espec: str, lams: np.ndarray) -> dict:
    """Respostas (λ, trimestre) de π, h, Δe e prêmio à trilha de Selic (desvio, p.p.) a partir de 2026T3."""
    p = modelo.carregar_calibracao(RAIZ / "config" / "calibracao.yaml")
    cfg = yaml.safe_load((RAIZ / "config" / "cenarios.yaml").read_text(encoding="utf-8"))
    extra = {"theta": 0.5} if espec == "P3" else {}
    q = R.preparar_espec(p, "P3_theta05" if espec == "P3" else espec, extra)
    q["dinamica_lambda"] = None
    T = cfg["horizonte"]
    cen = varredura.preparar_cenarios(q, cfg, ["B"], {"i_alvo": q["ini"]["i0"], "T_corte": 1})["B"]
    i0 = q["ini"]["i0"]
    base = np.full(T + 1, i0)
    choc = base.copy()
    k = min(len(trilha_i_q), T)
    choc[1:k + 1] += trilha_i_q[:k]
    guardar = ("pi", "h", "de", "prem", "i", "d_gross")
    res = {}
    for nome, i_path in (("base", base), ("choque", choc)):
        ov = {"i": i_path}
        if trilha_de_q is not None:
            de_b = np.zeros(T + 1)
            de_path = de_b.copy()
            kk = min(len(trilha_de_q), T)
            de_path[1:kk + 1] = trilha_de_q[:kk]
            ov["de"] = de_b if nome == "base" else de_path
        res[nome] = modelo.simular(q, cen["cen"], lams, lams, choques=None, plano=cen["plano"], override=ov,
                                   guardar=guardar)
    return {v: res["choque"][v] - res["base"][v] for v in guardar}


def para_trimestral(irf_m: pd.DataFrame, var: str) -> tuple[np.ndarray, np.ndarray]:
    """Média trimestral da resposta mensal (h = 0..35 → q = 1..12) e erro-padrão aproximado (média dos se)."""
    s = irf_m[irf_m["var"] == var].set_index("h")
    b = np.array([s.loc[3 * k:3 * k + 2, "b"].mean() for k in range(12)])
    se = np.array([s.loc[3 * k:3 * k + 2, "se"].mean() for k in range(12)])
    return b, se


# ---------------------------------------------------------------------------------------------- main

def main():
    SAIDA.mkdir(parents=True, exist_ok=True)
    m = painel_mensal()
    choque = choque_politica(m)
    resumo = {"choque": {"r2_regra": choque.attrs["r2"], "params": choque.attrs["params"],
                         "dp_pp": float(choque.std()), "n": int(choque.notna().sum()),
                         "inicio": str(choque.dropna().index.min().date()),
                         "fim": str(choque.dropna().index.max().date())}}
    choque.to_csv(SAIDA / "choque_politica.csv")

    # A) LP lineares
    vars_ = ["selic", "p_ipca", "p_ipca_livres", "ipca12", "pi_e", "hiato", "e", "dbgg"]
    irf = pd.concat([lp(m, choque, v) for v in vars_])
    irf.to_csv(SAIDA / "lp_linear.csv", index=False)
    irf_sem2020 = pd.concat([lp(m, choque, v, excluir_2020=True) for v in ("selic", "p_ipca", "ipca12")])
    irf_sem2020.to_csv(SAIDA / "lp_linear_sem2020.csv", index=False)
    # A') LP dependentes de estado
    med = m["dbgg"].median()
    estados = {"divida_alta": (m["dbgg"].shift(1) > med).astype(float).where(m["dbgg"].shift(1).notna()),
               "desancorado": (m["desvio_focus"].shift(1) > 1.0).astype(float).where(m["desvio_focus"].shift(1).notna())}
    irf_e = []
    for nome, est in estados.items():
        for v in ("selic", "p_ipca", "ipca12", "e", "pi_e"):
            irf_e.append(lp(m, choque, v, estado=est).assign(estado=nome))
    irf_e = pd.concat(irf_e)
    irf_e.to_csv(SAIDA / "lp_estado.csv", index=False)
    resumo["estados"] = {"dbgg_mediana": float(med),
                         "meses_divida_alta": int(estados["divida_alta"].sum()),
                         "meses_desancorado": int(estados["desancorado"].sum())}

    # B) Phillips
    ph = phillips(excluir_2020=True)
    ph_com2020 = phillips(excluir_2020=False)
    resumo["phillips"] = ph
    resumo["phillips_com_2020"] = {k: ph_com2020[k] for k in ("forma_modelo", "b2_teste", "p_inercia_zero",
                                                              "p_fiscal_zero", "fora_amostra_rmse")}

    # C) modelo × dados: trilha de Selic estimada → IPCA 12 meses simulado em cada especificação e λ
    i_q, _ = para_trimestral(irf, "selic")
    pi_q, pi_se = para_trimestral(irf, "ipca12")
    e_q, _ = para_trimestral(irf, "e")
    de_q = np.diff(np.concatenate([[0.0], e_q]))  # variação trimestral do câmbio implícita na resposta do nível
    lams = np.round(np.arange(0, 1.0001, 0.1), 2)
    linhas, trilhas = [], {}
    for espec in ("P1", "P2", "P3"):
        for versao, de_path in (("câmbio endógeno", None), ("câmbio na trilha estimada", de_q)):
            r = irf_modelo(i_q, de_path, espec, lams)
            sim = r["pi"][:, 1:13]
            for j, lam in enumerate(lams):
                dist = float(np.sum(((sim[j] - pi_q) / pi_se) ** 2))
                linhas.append({"especificacao": espec, "versao": versao, "lambda": float(lam), "distancia": dist,
                               "pi_q4": float(sim[j, 3]), "pi_q8": float(sim[j, 7]), "pi_q12": float(sim[j, 11]),
                               "pi_min": float(sim[j].min()), "pi_max": float(sim[j].max())})
                trilhas[f"{espec}|{versao}|{lam}"] = [float(x) for x in sim[j]]
    comp = pd.DataFrame(linhas)
    comp.to_csv(SAIDA / "modelo_vs_dados.csv", index=False)
    resumo["dados_trimestral"] = {"selic": i_q.round(3).tolist(), "ipca12": pi_q.round(3).tolist(),
                                  "ipca12_se": pi_se.round(3).tolist(), "cambio_nivel": e_q.round(3).tolist()}
    melhor = comp.loc[comp.groupby(["especificacao", "versao"])["distancia"].idxmin()]
    resumo["melhor_por_espec"] = melhor.to_dict(orient="records")
    (SAIDA / "trilhas_modelo.json").write_text(json.dumps(trilhas))
    (SAIDA / "resumo.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=1, default=float))

    # impressão
    pd.set_option("display.width", 200)
    print("Choque:", {k: resumo["choque"][k] for k in ("r2_regra", "dp_pp", "n", "inicio", "fim")})
    for v in vars_:
        s = irf[irf["var"] == v].set_index("h")
        print(f"{v:14s}", " ".join(f"h{h}:{s.loc[h,'b']:+.2f}({s.loc[h,'se']:.2f})" for h in (0, 3, 6, 12, 18, 24, 36)))
    for nome in estados:
        for v in ("p_ipca", "ipca12", "e"):
            s = irf_e[(irf_e["estado"] == nome) & (irf_e["var"] == v)]
            for c in ("choque_alto", "choque_baixo"):
                ss = s[s["coef"] == c].set_index("h")
                print(f"{nome:12s} {v:8s} {c:13s}", " ".join(f"h{h}:{ss.loc[h,'b']:+.2f}({ss.loc[h,'se']:.2f})"
                                                           for h in (0, 6, 12, 18, 24, 36)))
    print(json.dumps({k: ph[k] for k in ("n", "inicio", "fim", "forma_modelo", "b2_teste", "com_fiscal",
                                         "p_inercia_zero", "p_fiscal_zero", "irrestrita", "p_soma_1",
                                         "fora_amostra_rmse")}, ensure_ascii=False, indent=1))
    print({k: (round(v["rmse"], 3), round(v["bic"], 1)) for k, v in ph["ajuste"].items()})
    print(melhor.to_string(index=False))


if __name__ == "__main__":
    main()
