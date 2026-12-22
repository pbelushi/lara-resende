"""Teste do pacote fiscal na forma final de 2026: LC 239/2026 + EC 143/2026 + PL 6.155/2026.

Fontes (conferidas em 22/12/2026):
- LC 239, de 24/11/2026 (DOU extra): é o PLP 299/2026 no texto do Senado, ratificado pela Câmara sem mudanças e
  sancionado sem vetos. Impacto informado para 2027: R$ 45,1 a 56,1 bi. Mesma tradução de src/pacote_senado_2026.py
  (benefícios 35,05; contenção 15,55, dividida 60/40 entre custeio e investimento).
- EC 143, de 11/12/2026 (DOU extra de 13/12): gatilhos acionados quando a dívida bruta sobe em relação ao PIB
  (limite de 1,8% de crescimento real da despesa, custeio −30%, emendas −10%, fundo eleitoral −30%, pessoal
  corrigido só pela inflação), precatórios, revisão de benefícios. Economia de despesas em 2027: R$ 60 bi na versão
  promulgada (Agência Brasil/Agência Senado); R$ 70 bi na conta do ministro do Planejamento; R$ 78,4 bi na proposta.
- PL 6.155/2026 (receitas, aprovado e enviado à sanção): Cide-Digital, CSLL dos bancos de 20% para 25% (abril/2027),
  5% sobre rendimentos de títulos antes isentos. R$ 10 bi em 2027 (Agência Brasil); R$ 18 bi na conta do
  Legislativo; R$ 22 bi na do governo.

Composição da EC 143 (R$ bi de 2027): itens da proposta (apresentação do Executivo de 7/12, Tabela 2 da Nota Informativa
da Conorf/Senado sobre a PEC 26/2026), corrigidos pelo
que o Congresso mudou: emendas de 30% para 10% (17,2 → 5,7), Fundeb retirado (7,5 → 0), trava de pessoal criada no
Senado (+2). Soma 61,5, escalada para o total informado (60 no central, 70 no teto).
- custeio: custeio administrativo 4,1 + fundo eleitoral 0,5 + pessoal 2,0 + 60% da linha "crescimento real abaixo de 1,8% e LC 239" (12,3)
- investimento: 40% dessa linha
- emendas: 5,7
- transferências: combate a fraudes 16,0 + uniformização de critérios 5,9 (benefícios do INSS e assistenciais)
- verbas_teto: precatórios 15,0 (item de despesa com canal de consumo de alta renda e multiplicador 0,3, o mais
  próximo de pagamentos a credores judiciais)
PL 6.155 → renuncias e beneficios, metade cada (ambos com multiplicador 0,3).

Total central: 50,6 + 60 + 10 = R$ 120,6 bi = 0,82% do PIB de 2027. Piso: 45,1 + 60 + 10 = 115,1.
Teto: 56,1 + 70 + 22 = 148,1 (1,01% do PIB).
Variante "gatilhos só em 2027": custeio, investimento e emendas zeram a partir de 2028T1 (a contenção da LC 239 é
devolvida e os gatilhos da EC desligam); ficam benefícios tributários, receitas, transferências e precatórios.

Uso: python -m src.pacote_final_2026
"""
import copy
import json

import numpy as np
import pandas as pd
import yaml

from . import busca_aleatoria as B
from . import modelo, varredura
from . import recessivo as R
from .busca_contra_mercado import HOSTIL, SAIDA as SAIDA_CM
from .credibilidades_separadas import RAIZ, REF, simular_combo
from .lambda_dinamico_aplicacao import CENTRAL
from .pacote_governo_2026 import PIB27, combo_governo, lambda_star, rodar_grupo
from .pacote_governo_2026_diagnostico import medir
from . import pacote_senado_2026 as S  # noqa: F401  (instala o patch de fim_contencao)

SAIDA = RAIZ / "outputs" / "v2_2" / "pacote_final_2026"
N = 1000
T_2028T1 = 6

LC239 = {"beneficios": 35.05, "custeio": 0.6 * 15.55, "investimento": 0.4 * 15.55}
EC143_ITENS = {"custeio": 4.1 + 0.5 + 2.0 + 0.6 * 12.3, "investimento": 0.4 * 12.3, "emendas": 5.7,
               "transferencias": 16.0 + 5.9, "verbas_teto": 15.0}
TEMPORARIOS = ("custeio", "investimento", "emendas")

_pacote_de_senado = B.pacote_de


def _pacote_de(c, T):
    pac, aloc = _pacote_de_senado(c, T)
    if c.get("fim_gatilhos") is not None:
        for it in pac:
            if it["chave"] in TEMPORARIOS:
                tr = it["trilha"].copy()
                tr[c["fim_gatilhos"]:] = 0.0
                it["trilha"] = tr
    return pac, aloc


B.pacote_de = _pacote_de


def composicao(lc: float = 50.6, ec: float = 60.0, pl: float = 10.0) -> dict:
    f_lc = lc / sum(LC239.values())
    f_ec = ec / sum(EC143_ITENS.values())
    itens = {k: 0.0 for k in B.ITENS}
    for k, v in LC239.items():
        itens[k] += v * f_lc
    for k, v in EC143_ITENS.items():
        itens[k] += v * f_ec
    itens["renuncias"] += pl / 2
    itens["beneficios"] += pl / 2
    return itens


def combo_final(lc=50.6, ec=60.0, pl=10.0, gatilhos_2027=False) -> dict:
    itens = composicao(lc, ec, pl)
    total = sum(itens.values())
    c = combo_governo(total)
    c["pesos"] = [itens[k] / total for k in B.ITENS]
    c["fim_contencao"] = None
    c["fim_gatilhos"] = T_2028T1 if gatilhos_2027 else None
    return c


def main():
    SAIDA.mkdir(parents=True, exist_ok=True)
    p = modelo.carregar_calibracao(RAIZ / "config" / "calibracao.yaml")
    cfg = yaml.safe_load((RAIZ / "config" / "cenarios.yaml").read_text(encoding="utf-8"))
    for k in ("R", "s"):
        if k not in R.GUARDAR:
            R.GUARDAR = R.GUARDAR + (k,)
    choques = varredura.sortear_choques(p, N, cfg["horizonte"], 42)

    comp = pd.DataFrame([{"item": k, "rs_bi_central": round(v, 2), "pct_pib": round(100 * v / PIB27, 4)}
                         for k, v in composicao().items() if v > 0])
    comp.to_csv(SAIDA / "composicao.csv", index=False)
    print(comp.to_string(index=False), "\ntotal", round(comp.rs_bi_central.sum(), 1))

    fin = combo_final()
    casos = [("final (R$ 120,6 bi; 0,82% do PIB)", fin),
             ("final, piso (R$ 115,1 bi)", combo_final(45.1, 60.0, 10.0)),
             ("final, teto (R$ 148,1 bi)", combo_final(56.1, 70.0, 22.0)),
             ("final, gatilhos só em 2027", combo_final(gatilhos_2027=True)),
             ("LC 239 sozinha (R$ 50,6 bi)", S.combo_senado(50.6)),
             ("sem ajuste (S)", REF["S"])]

    # 1) λ fixo, diagonal: adesão mínima
    ls = []
    for e in ("P2", "P1", "P3_theta05"):
        ls += lambda_star([casos[0], casos[3], casos[4]], p, cfg, e, choques)
    d0 = pd.DataFrame(ls)
    d0.to_csv(SAIDA / "lambda_star.csv", index=False)
    print(d0.to_string(index=False))

    # 2) cenários: credibilidades baixas (regra central), mercado hostil, hostil com θ = 0,32
    lp_baixa = np.random.default_rng(2027).uniform(0.2, 0.5, N)
    lp_hostil = np.random.default_rng(2027).uniform(0.0, 0.3, N)
    linhas = []
    for e in ("P2", "P1"):
        for lf in (0.2, 0.35, 0.5):
            linhas += [{**l, "lambda_fiscal": lf} for l in
                       rodar_grupo("baixa, regra central", casos, p, cfg, e, choques, lp_baixa, np.full(N, lf), CENTRAL)]
            linhas += [{**l, "lambda_fiscal": lf} for l in
                       rodar_grupo("baixa, regra central, salto +0,8", casos[:1], p, cfg, e, choques, lp_baixa,
                                   np.full(N, lf), CENTRAL, salto=0.8)]
        for lf in (0.0, 0.15, 0.3):
            linhas += [{**l, "lambda_fiscal": lf} for l in
                       rodar_grupo("hostil", casos, p, cfg, e, choques, lp_hostil, np.full(N, lf), HOSTIL)]
            linhas += [{**l, "lambda_fiscal": lf} for l in
                       rodar_grupo("hostil, θ = 0,32", [casos[0], casos[3], casos[4]], p, cfg, e, choques, lp_hostil,
                                   np.full(N, lf), HOSTIL, theta=0.32)]
    df = pd.DataFrame(linhas)
    df.to_csv(SAIDA / "cenarios_detalhe.csv", index=False)
    agg = (df.groupby(["grupo", "especificacao", "pacote"], sort=False)
           [["p_banda", "p_teto", "atividade_ate_2030", "divida_t0", "divida_2030T4"]].mean().round(3).reset_index())
    agg.to_csv(SAIDA / "cenarios_resumo.csv", index=False)
    print(agg.to_string(index=False))

    # 3) diagnóstico (P2) e trajetória da dívida (para saber se o gatilho da EC 143 segue ligado)
    grupos = [("baixa, regra central", lp_baixa, (0.2, 0.35, 0.5), CENTRAL, 0.0),
              ("hostil", lp_hostil, (0.0, 0.15, 0.3), HOSTIL, 0.0),
              ("hostil, θ = 0,32", lp_hostil, (0.0, 0.15, 0.3), HOSTIL, 0.32)]
    linhas, traj = [], []
    for g, lp, lfs, regra, th in grupos:
        for rot, c in (casos[0], casos[3], casos[4]):
            vals, ds = [], []
            for lf in lfs:
                q0 = copy.deepcopy(p)
                q0["dinamica_lambda"], q0["indexacao_meta"] = regra, th
                tr, q, _ = simular_combo(c, q0, cfg, "P2", choques, lp, np.full(N, lf))
                vals.append(medir(tr, q))
                ds.append(np.nanmedian(tr["d_gross"], axis=0))
            linhas.append({"grupo": g, "pacote": rot, **pd.DataFrame(vals).mean().round(3).to_dict()})
            dm = np.mean(ds, axis=0)
            traj.append({"grupo": g, "pacote": rot,
                         **{f"t{t}": round(float(dm[t]), 2) for t in range(0, min(len(dm), 19))}})
    d1 = pd.DataFrame(linhas)
    d1.to_csv(SAIDA / "diagnostico.csv", index=False)
    print(d1.to_string(index=False))
    d3 = pd.DataFrame(traj)
    d3.to_csv(SAIDA / "trajetoria_divida_P2.csv", index=False)
    print(d3.to_string(index=False))

    # 4) base do PLOA 2027 (+0,61 p.p., como em src/pacote_senado_2026_base_oficial.py) e escala com a composição final
    linhas = []
    tot0 = 100 * 120.6 / PIB27
    for rot, tot in (("final", tot0), ("final com a base do PLOA", tot0 + 0.61), ("escala 2%", 2.0),
                     ("escala 3%", 3.0), ("escala 4%", 4.0)):
        c = combo_final()
        c["total"] = tot
        for g, lp, lfs, regra, th in grupos:
            vals = []
            for lf in lfs:
                q0 = copy.deepcopy(p)
                q0["dinamica_lambda"], q0["indexacao_meta"] = regra, th
                tr, q, _ = simular_combo(c, q0, cfg, "P2", choques, lp, np.full(N, lf))
                vals.append(medir(tr, q))
            linhas.append({"caso": rot, "total_pct_pib": round(tot, 3), "grupo": g,
                           **pd.DataFrame(vals).mean().round(3).to_dict()})
    d4 = pd.DataFrame(linhas)
    d4.to_csv(SAIDA / "base_oficial_e_escala.csv", index=False)
    print(d4.to_string(index=False))

    (SAIDA / "premissas.json").write_text(json.dumps(
        {"PIB27": PIB27, "lc239": LC239, "ec143_itens_proposta_corrigida": EC143_ITENS,
         "central": {"lc": 50.6, "ec": 60.0, "pl": 10.0}, "piso": {"lc": 45.1, "ec": 60.0, "pl": 10.0},
         "teto": {"lc": 56.1, "ec": 70.0, "pl": 22.0}, "N": N, "semente": 42}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
