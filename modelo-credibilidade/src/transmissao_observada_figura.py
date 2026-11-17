"""Figura: resposta do IPCA 12 meses a um choque de +1 p.p. na Selic (dados, 2005–2026) e nas três especificações.

Uso: python -m src.transmissao_observada_figura
"""
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from .transmissao_observada import SAIDA

COR = {"dados": "#1f1f1f", "P1": "#2a6fdb", "P2": "#d9822b", "P3": "#3a9d5d"}


def main():
    r = json.loads((SAIDA / "resumo.json").read_text())
    t = json.loads((SAIDA / "trilhas_modelo.json").read_text())
    q = np.arange(1, 13)
    d = r["dados_trimestral"]
    pi, se, sel = np.array(d["ipca12"]), np.array(d["ipca12_se"]), np.array(d["selic"])
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2), gridspec_kw={"width_ratios": [1, 1.6]})
    ax[0].plot(q, sel, color=COR["dados"], lw=2)
    ax[0].axhline(0, color="#999", lw=0.8)
    ax[0].set_title("Selic após o choque (p.p.)", fontsize=10, loc="left")
    ax[0].set_xlabel("trimestres após o choque")
    ax[1].fill_between(q, pi - 1.645 * se, pi + 1.645 * se, color="#bbb", alpha=0.5, lw=0, label="dados, IC 90%")
    ax[1].plot(q, pi, color=COR["dados"], lw=2, label="dados (projeções locais)")
    for esp in ("P1", "P2", "P3"):
        ax[1].plot(q, t[f"{esp}|câmbio endógeno|0.5"], color=COR[esp], lw=1.6, label=f"{esp}, λ = 0,5")
        ax[1].plot(q, t[f"{esp}|câmbio endógeno|0.8"], color=COR[esp], lw=1.2, ls="--", label=f"{esp}, λ = 0,8")
    ax[1].axhline(0, color="#999", lw=0.8)
    ax[1].set_title("IPCA 12 meses (p.p.)", fontsize=10, loc="left")
    ax[1].set_xlabel("trimestres após o choque")
    ax[1].legend(fontsize=7.5, ncol=2, frameon=False, loc="lower left")
    for a in ax:
        a.spines[["top", "right"]].set_visible(False)
        a.tick_params(labelsize=8)
    fig.suptitle("Choque de +1 p.p. na Selic: resposta observada (2005–2026) e simulada com a mesma trilha de juros",
                 fontsize=10.5, x=0.01, ha="left")
    fig.tight_layout()
    for ext in ("png", "svg"):
        fig.savefig(SAIDA / f"irf_ipca_dados_vs_modelo.{ext}", dpi=200)


if __name__ == "__main__":
    main()
