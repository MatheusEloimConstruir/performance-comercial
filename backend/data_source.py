import os
import threading
import time
from pathlib import Path

import oracledb
import pandas as pd
from calendar import monthrange
from dotenv import load_dotenv

load_dotenv()

# Valores reais de Produto.CATEGORIA no Oracle (maiúsculo, sem acento —
# confirmado pelas medidas DAX 'Real Fat Cat'/'Fat Categorias 2' do PBIX).
PRIORITY_CATEGORIES = ["WHISKY", "RUM", "ENERGETICO"]

MESES_PT = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]

# Metas ainda não está no Oracle: é mantida manualmente numa planilha Excel
# num compartilhamento de rede (\\192.168.1.5\Projeto PowerBI2\Metas\...).
# Por ora, seguimos lendo do mock local até decidirmos como ler a rede.
EXCEL_METAS_PATH = Path(__file__).parent.parent / "data" / "massa_de_dados_performance_comercial.xlsx"

# Segundos que os dados ficam em cache antes de reconsultar o Oracle.
# A query de Vendas puxa ~2,5 anos de histórico da VIEW_MOV_VENDAS_APDIST e
# leva minutos pra rodar — um TTL menor que isso faria toda chamada disparar
# uma recarga completa (e, com várias TVs batendo na API, várias recargas
# simultâneas). 5 minutos dá uma sensação de "quase ao vivo" sem martelar o
# banco. Ajustável via env var pra quando o volume de dados mudar.
CACHE_TTL_SECONDS = int(os.environ.get("CACHE_TTL_SECONDS", "300"))

# Queries idênticas às usadas no PBIX (extraídas do Power Query M via
# pbi-tools), contra o schema real do ERP (tabelas PC*).
_QUERY_FILIAL = "SELECT F.CODIGO FILIAL FROM PCFILIAL F WHERE F.CODIGO <> 99"

_QUERY_GERENTE = "SELECT G.CODGERENTE, G.NOMEGERENTE GERENTE FROM PCGERENTE G"

_QUERY_SUPERVISOR = """
SELECT S.CODSUPERVISOR, S.NOME SUPERVISOR, S.POSICAO, S.TIPOSUPERVISOR, S.CODGERENTE
FROM PCSUPERV S
"""

_QUERY_RCA = """
SELECT U.CODUSUR CODRCA, U.NOME RCA,
       CASE U.TIPOVEND
         WHEN 'E' THEN 'EXTERNO'
         WHEN 'I' THEN 'INTERNO'
         WHEN 'P' THEN 'PROMOTOR'
       END CATEGORIA,
       U.TIPOVEND, U.CODSUPERVISOR, U.DTULTALTERACAO
FROM PCUSUARI U, PCSUPERV S
WHERE U.CODSUPERVISOR = S.CODSUPERVISOR
"""

_QUERY_CLIENTES = """
SELECT c.codcli, c.cliente, c.fantasia, c.bairroent bairro, nvl(c.telent,0) telefone,
       c.municent municipio, c.estent uf, c.enderent endereco, c.cepent cep, c.dtcadastro,
       c.tipofj, c.cgcent "cpf/cnpj", c.ieent ie, c.codusur1 codrca, c.codusur2 codrca2,
       c.limcred, c.codcob, c.email, c.codplpag, c.bloqueio, c.codatv1,
       CASE WHEN c.dtexclusao IS NOT NULL THEN 'I' ELSE 'A' END STATUS,
       max(nvl(c.dtultcomp,'01-jul-2019')) "ULT COMP",
       (TO_DATE(SYSDATE,'DD,MM,YY') - c.dtultcomp) "DIAS SEM COMPRA",
       CASE WHEN trunc(c.dtcadastro) >= trunc(sysdate,'MONTH') THEN 1 ELSE 0 END "CADASTRO NOVO",
       a.ramo
FROM pcclient c, pcativi a
WHERE c.codatv1 = a.codativ
AND c.codatv1 <> 7
GROUP BY
       c.codcli, c.cliente, c.fantasia, c.bairroent, c.telent, c.municent, c.estent,
       c.enderent, c.cepent, c.tipofj, c.cgcent, c.ieent, c.codusur1, c.codusur2,
       c.limcred, c.codcob, c.email, c.codplpag, c.bloqueio, c.dtexclusao, c.dtultcomp,
       c.dtcadastro, c.codatv1, a.ramo
"""

_QUERY_PRODUTO = """
SELECT P.CODPROD, P.DESCRICAO PRODUTO, P.NOMEECOMMERCE AS "DESCRICAO COMPLETA",
       P.CODFORNEC, F.FORNECEDOR, P.EMBALAGEM, P.UNIDADE, P.PESOLIQ,
       M.CODMARCA, M.MARCA, P.CODEPTO, D.DESCRICAO DEPARTAMENTO, P.CODSEC,
       S.DESCRICAO SECAO, P.CODCATEGORIA, C.CATEGORIA, P.CODSUBCATEGORIA,
       SC.SUBCATEGORIA, P.CODAUXILIAR EAN, P.CODAUXILIAR2 DUN14, P.QTUNITCX,
       P.REVENDA,
       CASE WHEN P.OBS2 = 'FL' THEN 'FORA DE LINHA' ELSE 'EM LINHA' END STATUS,
       P.PERICM, P.PERPIS, P.PERCOFINS, P.NBM NCM,
       CASE WHEN P.DTEXCLUSAO IS NOT NULL THEN 'EXCLUIDO' ELSE 'ATIVO' END SITUACAO,
       T1.CODST, T1.CODICM, T1.CODICMTAB
FROM PCPRODUT P, PCFORNEC F, PCMARCA M, PCSECAO S, PCCATEGORIA C, PCSUBCATEGORIA SC,
     PCDEPTO D, PCTRIBUT T1, PCTABTRIB T2
WHERE P.CODFORNEC = F.CODFORNEC
AND P.CODMARCA = M.CODMARCA
AND P.CODEPTO = D.CODEPTO
AND P.CODSEC = S.CODSEC
AND D.CODEPTO = S.CODEPTO
AND P.CODCATEGORIA = C.CODCATEGORIA
AND S.CODSEC = C.CODSEC
AND P.CODSUBCATEGORIA = SC.CODSUBCATEGORIA
AND C.CODCATEGORIA = SC.CODCATEGORIA
AND S.CODSEC = SC.CODSEC
AND T1.CODST = T2.CODST
AND T2.CODPROD = P.CODPROD
AND T2.CODFILIALNF = 1
AND T2.UFDESTINO = 'PE'
"""

# View já pronta com a mesma agregação usada no PBIX (grupo de produto por
# tamanho/edição de lata — não confundir com Produto.CATEGORIA, que é o que
# usamos para "classe de produto" nos painéis). Mantém o filtro de POSICAO
# e a data de corte originais do relatório.
_QUERY_VENDAS = """
SELECT DADOS.TIPO STATUS
      ,DADOS.NUMPED
      ,DADOS.NUMNOTA
      ,DADOS.CONDVENDA TIPOVENDA
      ,DADOS.FILIAL
      ,DADOS.DATA
      ,DADOS.DATAFAT
      ,DADOS.CODUSUR CODRCA
      ,DADOS.CODSUPERVISOR
      ,DADOS.CODFORNEC
      ,DADOS.CODCLI
      ,DADOS.CODPROD
      ,DADOS.CODMARCA
      ,CASE WHEN DADOS.CODPROD IN (438,518,1390) THEN 'EDITION250ML'
       WHEN DADOS.CODPROD IN (440) THEN 'AÇAI'
       WHEN DADOS.CODPROD IN (955) THEN 'COCO'
       WHEN DADOS.CODPROD IN (516,517,1366,1367,1368,1384,1521,1520) THEN 'REGULAR250ML'
       WHEN DADOS.CODPROD = 439 THEN '355ML'
       WHEN DADOS.CODPROD = 441 THEN '473ML'
       WHEN DADOS.CODPROD IN (519,1369) THEN 'SUGARFREE'
       WHEN DADOS.CODPROD = 520 THEN 'TROPICAL'
       WHEN DADOS.CODPROD = 1592 THEN 'MELANCIA'
       ELSE '' END GRUPO
      ,SUM(DADOS.VLVENDA) VLVENDABRUTA
      ,(SUM(DADOS.VLVENDA) - SUM(DADOS.VLDEVOLUCAO)-SUM(DADOS.VLDEVOLAVULSA)) VLVENDALIQUIDA
      ,( (SUM(DADOS.VLVENDA) - SUM(DADOS.VLDEVOLUCAO))-SUM(DADOS.VLDEVOLAVULSA) - (SUM(DADOS.VLCMV) - SUM(DADOS.VLCMVDEVOLUCAO)) ) VLLUCRO
      ,(SUM(DADOS.VLCMV) - SUM(DADOS.VLCMVDEVOLUCAO)) VLCUSTO
      ,SUM(DADOS.VLDEVOLUCAO) VLDEVOL
      ,0 VLDEVOLAVULSA
      ,SUM(DADOS.QT) QT
      ,SUM(DADOS.QTDEVOL) QTDEVOL
      ,(SUM(DADOS.QT)-SUM(DADOS.QTDEVOL)-SUM(DADOS.QTDEVOLAVULSA)) QTLIQUIDA
      ,SUM(DADOS.VLFRETE) FRETE
FROM VIEW_MOV_VENDAS_APDIST DADOS
WHERE DADOS.POSICAO <> 'DA'
AND DADOS.DATA >= '01-JAN-2024'
GROUP BY DADOS.TIPO
      ,DADOS.CONDVENDA
      ,DADOS.FILIAL
      ,DADOS.DATA
      ,DADOS.DATAFAT
      ,DADOS.CODUSUR
      ,DADOS.CODSUPERVISOR
      ,DADOS.CODFORNEC
      ,DADOS.CODPROD
      ,DADOS.CODMARCA
      ,DADOS.NUMPED
      ,DADOS.NUMNOTA
      ,DADOS.CODCLI
      ,DADOS.VLFRETE
"""


def _conectar():
    dsn = oracledb.makedsn(
        os.environ["DB_HOST"],
        int(os.environ.get("DB_PORT", "1521")),
        service_name=os.environ["DB_SERVICE_NAME"],
    )
    return oracledb.connect(user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"], dsn=dsn)


def _carregar_dados_oracle():
    conn = _conectar()
    try:
        dados = {
            "filial": pd.read_sql(_QUERY_FILIAL, conn),
            "gerente": pd.read_sql(_QUERY_GERENTE, conn),
            "supervisor": pd.read_sql(_QUERY_SUPERVISOR, conn),
            "rca": pd.read_sql(_QUERY_RCA, conn),
            "clientes": pd.read_sql(_QUERY_CLIENTES, conn),
            "produto": pd.read_sql(_QUERY_PRODUTO, conn),
            "vendas": pd.read_sql(_QUERY_VENDAS, conn),
        }
    finally:
        conn.close()

    xl = pd.ExcelFile(EXCEL_METAS_PATH)
    dados["metas"] = xl.parse("Metas")

    dados["vendas"]["DATA"] = pd.to_datetime(dados["vendas"]["DATA"])
    dados["metas"]["DATA"] = pd.to_datetime(dados["metas"]["DATA"])

    # 'Real Faturamento'/'Real Cobertura Geral' no PBIX só consideram venda
    # normal (TIPOPEDIDO = 1), excluindo bonificação (5), transferência (10)
    # etc. Aplicamos aqui pra todo cálculo de faturamento/cobertura seguir
    # a mesma regra.
    dados["vendas"] = dados["vendas"][dados["vendas"]["TIPOVENDA"] == 1].copy()

    # Categoria de produto (Whisky/Rum/Energético etc.) vem de Produto.CATEGORIA,
    # não do campo GRUPO da view de vendas (que é tamanho/edição de lata).
    dados["vendas"] = dados["vendas"].merge(
        dados["produto"][["CODPROD", "CATEGORIA"]], on="CODPROD", how="left"
    )

    return dados


_cache = {"dados": None, "carregado_em": 0.0}
_cache_lock = threading.Lock()
_refresh_thread_iniciada = False


def _refresh_loop():
    # Atualiza o cache em segundo plano, uma vez a cada CACHE_TTL_SECONDS.
    # Isso mantém get_dados() sempre instantâneo depois da primeira carga —
    # nenhuma requisição de TV nunca mais espera os ~5 min da query no Oracle.
    # Se a recarga falhar (rede, banco fora do ar), mantém servindo os
    # últimos dados bons em vez de derrubar o painel.
    while True:
        time.sleep(CACHE_TTL_SECONDS)
        try:
            dados = _carregar_dados_oracle()
            with _cache_lock:
                _cache["dados"] = dados
                _cache["carregado_em"] = time.monotonic()
        except Exception as e:
            print(f"[refresh] erro ao recarregar dados do Oracle, mantendo cache anterior: {e}")


def get_dados():
    global _refresh_thread_iniciada
    with _cache_lock:
        if _cache["dados"] is None:
            _cache["dados"] = _carregar_dados_oracle()
            _cache["carregado_em"] = time.monotonic()
        if not _refresh_thread_iniciada:
            threading.Thread(target=_refresh_loop, daemon=True).start()
            _refresh_thread_iniciada = True
        return _cache["dados"]


def _faixa_cliente(valor):
    # Réplica literal da medida FAIXA do PBIX (ver memória dax-metrics-performance-comercial),
    # incluindo o buraco de borda em exatamente 10000 (cai em SEM FAIXA, não em FAIXA 4).
    if 300 <= valor < 1500:
        return "FAIXA 1"
    if 1500 <= valor < 5000:
        return "FAIXA 2"
    if 5000 <= valor < 10000:
        return "FAIXA 3"
    if valor > 10000:
        return "FAIXA 4"
    return "SEM FAIXA"


def _rcas_do_supervisor(dados, cod_supervisor):
    rca = dados["rca"]
    return rca[rca["CODSUPERVISOR"] == cod_supervisor]["CODRCA"].tolist()


def _meta_mensal_rca(dados, cod_rca, ano, mes, coluna="FATURAMENTO"):
    metas = dados["metas"]
    linha = metas[
        (metas["CODRCA"] == cod_rca)
        & (metas["DATA"].dt.year == ano)
        & (metas["DATA"].dt.month == mes)
    ]
    return float(linha[coluna].sum())


def _meta_dia_rca(dados, cod_rca, data, coluna="FATURAMENTO"):
    # A fonte "oficial" de meta diária seria a tabela 'Metas Diárias' (Google
    # Sheets, meta por cliente), mas ela existe só de nome — confirmado com o
    # usuário que ninguém alimenta essa planilha na prática. Não vale conectar
    # nela como se fosse dado real. Por isso: meta mensal do RCA / dias
    # corridos do mês, que é a aproximação mais razoável disponível hoje.
    dias_no_mes = monthrange(data.year, data.month)[1]
    meta_mensal = _meta_mensal_rca(dados, cod_rca, data.year, data.month, coluna)
    return meta_mensal / dias_no_mes


def _carteira_dia_rca(dados, cod_rca):
    # Ainda não usamos a tabela real 'Dia de Visita' (agenda por dia da semana);
    # por ora toda a carteira ativa do RCA conta como "prevista hoje".
    # STATUS "A"/"I" e CODRCA2 (RCA secundário) replicam a medida real 'Carteira RCA'.
    clientes = dados["clientes"]
    ativos = clientes[
        ((clientes["CODRCA"] == cod_rca) | (clientes["CODRCA2"] == cod_rca))
        & (clientes["STATUS"] == "A")
    ]
    return ativos["CODCLI"].tolist()


def _vendas_do_dia_rca(dados, cod_rca, data):
    vendas = dados["vendas"]
    return vendas[(vendas["CODRCA"] == cod_rca) & (vendas["DATA"] == pd.Timestamp(data))]


def _faturamento_por_categoria(vendas_dia):
    if vendas_dia.empty:
        return {}
    soma = vendas_dia.groupby("CATEGORIA")["VLVENDALIQUIDA"].sum()
    return {k: float(v) for k, v in soma.items()}


def get_data_mais_recente():
    # Preferir uma data cujo mês também tenha linha em Metas (mock só cobre
    # mar-jun/2026, enquanto Vendas vai até julho) pra não cair em meta zerada.
    dados = get_dados()
    meses_com_meta = set(zip(dados["metas"]["DATA"].dt.year, dados["metas"]["DATA"].dt.month))
    vendas_datas = dados["vendas"]["DATA"].dt.date
    validas = [d for d in vendas_datas if (d.year, d.month) in meses_com_meta]
    return max(validas) if validas else vendas_datas.max()


def get_diario(data):
    dados = get_dados()
    supervisores = dados["supervisor"]

    equipes = []
    total = {
        "carteira_dia": 0,
        "cobertura_dia": 0,
        "meta_faturamento_dia": 0.0,
        "realizado_faturamento_dia": 0.0,
        "faturamento_por_categoria": {},
        "kpi_prioritario_realizado": 0.0,
        "kpi_prioritario_meta": 0.0,
    }

    for _, sup in supervisores.iterrows():
        cod_sup = sup["CODSUPERVISOR"]
        rcas = _rcas_do_supervisor(dados, cod_sup)

        carteira = set()
        cobertos = set()
        meta_dia = 0.0
        realizado_dia = 0.0
        kpi_meta_dia = 0.0
        fat_categoria = {}
        vendas_equipe = []

        for cod_rca in rcas:
            carteira.update(_carteira_dia_rca(dados, cod_rca))
            meta_dia += _meta_dia_rca(dados, cod_rca, data)
            kpi_meta_dia += _meta_dia_rca(dados, cod_rca, data, coluna="CATEGORIAS")
            vendas_dia = _vendas_do_dia_rca(dados, cod_rca, data)
            vendas_equipe.append(vendas_dia)
            realizado_dia += float(vendas_dia["VLVENDALIQUIDA"].sum())
            cobertos.update(vendas_dia["CODCLI"].tolist())

        vendas_equipe_df = pd.concat(vendas_equipe) if vendas_equipe else pd.DataFrame()
        fat_categoria = _faturamento_por_categoria(vendas_equipe_df)
        kpi_realizado = float(
            vendas_equipe_df[vendas_equipe_df["CATEGORIA"].isin(PRIORITY_CATEGORIES)]["VLVENDALIQUIDA"].sum()
        ) if not vendas_equipe_df.empty else 0.0

        equipe = {
            "supervisor": sup["SUPERVISOR"],
            "carteira_dia": len(carteira),
            "cobertura_dia": len(cobertos),
            "cobertura_pct": (len(cobertos) / len(carteira)) if carteira else 0.0,
            "meta_faturamento_dia": round(meta_dia, 2),
            "realizado_faturamento_dia": round(realizado_dia, 2),
            "faturamento_por_categoria": fat_categoria,
            "kpi_prioritario_realizado": round(kpi_realizado, 2),
            "kpi_prioritario_meta": round(kpi_meta_dia, 2),
        }
        equipes.append(equipe)

        total["carteira_dia"] += len(carteira)
        total["cobertura_dia"] += len(cobertos)
        total["meta_faturamento_dia"] += meta_dia
        total["realizado_faturamento_dia"] += realizado_dia
        total["kpi_prioritario_realizado"] += kpi_realizado
        total["kpi_prioritario_meta"] += kpi_meta_dia
        for cat, val in fat_categoria.items():
            total["faturamento_por_categoria"][cat] = total["faturamento_por_categoria"].get(cat, 0.0) + val

    total["meta_faturamento_dia"] = round(total["meta_faturamento_dia"], 2)
    total["realizado_faturamento_dia"] = round(total["realizado_faturamento_dia"], 2)
    total["kpi_prioritario_realizado"] = round(total["kpi_prioritario_realizado"], 2)
    total["kpi_prioritario_meta"] = round(total["kpi_prioritario_meta"], 2)
    total["cobertura_pct"] = (total["cobertura_dia"] / total["carteira_dia"]) if total["carteira_dia"] else 0.0

    return {
        "data": data.isoformat(),
        "equipes": equipes,
        "total_geral": total,
    }


def get_meses_disponiveis():
    dados = get_dados()
    meses = sorted(set(zip(dados["metas"]["DATA"].dt.year, dados["metas"]["DATA"].dt.month)))
    return [{"ano": a, "mes": m} for a, m in meses]


def get_mensal(ano, mes):
    dados = get_dados()
    vendas = dados["vendas"]
    supervisores = dados["supervisor"]

    vendas_mes = vendas[(vendas["DATA"].dt.year == ano) & (vendas["DATA"].dt.month == mes)]
    dias_no_mes = monthrange(ano, mes)[1]
    dias = list(range(1, dias_no_mes + 1))

    cobertura_dia = []
    faturamento_dia = []
    venda_por_classe_dia = {}
    for dia in dias:
        vendas_do_dia = vendas_mes[vendas_mes["DATA"].dt.day == dia]
        cobertura_dia.append(int(vendas_do_dia["CODCLI"].nunique()))
        faturamento_dia.append(round(float(vendas_do_dia["VLVENDALIQUIDA"].sum()), 2))
        for categoria, valor in _faturamento_por_categoria(vendas_do_dia).items():
            venda_por_classe_dia.setdefault(categoria, [0.0] * dias_no_mes)
            venda_por_classe_dia[categoria][dia - 1] = round(valor, 2)

    por_supervisor = []
    total_meta = 0.0
    total_realizado = 0.0
    for _, sup in supervisores.iterrows():
        cod_sup = sup["CODSUPERVISOR"]
        rcas = _rcas_do_supervisor(dados, cod_sup)
        meta_mensal = sum(_meta_mensal_rca(dados, r, ano, mes) for r in rcas)
        realizado_mensal = float(vendas_mes[vendas_mes["CODRCA"].isin(rcas)]["VLVENDALIQUIDA"].sum())
        por_supervisor.append({
            "supervisor": sup["SUPERVISOR"],
            "meta_mensal": round(meta_mensal, 2),
            "realizado_mensal": round(realizado_mensal, 2),
        })
        total_meta += meta_mensal
        total_realizado += realizado_mensal

    return {
        "ano": ano,
        "mes": mes,
        "dias": dias,
        "evolucao": {
            "cobertura": cobertura_dia,
            "faturamento": faturamento_dia,
            "venda_por_classe": venda_por_classe_dia,
        },
        "por_supervisor": por_supervisor,
        "total_geral": {
            "meta_mensal": round(total_meta, 2),
            "realizado_mensal": round(total_realizado, 2),
        },
    }


def get_anos_disponiveis():
    dados = get_dados()
    return sorted(dados["vendas"]["DATA"].dt.year.unique().tolist())


def get_anual(ano):
    dados = get_dados()
    vendas = dados["vendas"].copy()
    metas = dados["metas"]

    vendas_ano = vendas[vendas["DATA"].dt.year == ano]
    vendas_ano_anterior = vendas[vendas["DATA"].dt.year == ano - 1]

    venda_por_categoria_mensal = {}
    for mes in range(1, 13):
        vendas_mes = vendas_ano[vendas_ano["DATA"].dt.month == mes]
        for categoria, valor in _faturamento_por_categoria(vendas_mes).items():
            venda_por_categoria_mensal.setdefault(categoria, [0.0] * 12)
            venda_por_categoria_mensal[categoria][mes - 1] = round(valor, 2)

    faturamento_atual = [0.0] * 12
    faturamento_meta = [0.0] * 12
    for mes in range(1, 13):
        faturamento_atual[mes - 1] = round(
            float(vendas_ano[vendas_ano["DATA"].dt.month == mes]["VLVENDALIQUIDA"].sum()), 2
        )
        meta_mes = metas[(metas["DATA"].dt.year == ano) & (metas["DATA"].dt.month == mes)]
        faturamento_meta[mes - 1] = round(float(meta_mes["FATURAMENTO"].sum()), 2)

    tem_dado_ano_anterior = not vendas_ano_anterior.empty
    faturamento_ano_anterior = [0.0] * 12
    if tem_dado_ano_anterior:
        for mes in range(1, 13):
            faturamento_ano_anterior[mes - 1] = round(
                float(vendas_ano_anterior[vendas_ano_anterior["DATA"].dt.month == mes]["VLVENDALIQUIDA"].sum()), 2
            )

    faixas_ordem = ["FAIXA 1", "FAIXA 2", "FAIXA 3", "FAIXA 4", "SEM FAIXA"]
    venda_por_faixa_mensal = {f: [0.0] * 12 for f in faixas_ordem}
    for mes in range(1, 13):
        vendas_mes = vendas_ano[vendas_ano["DATA"].dt.month == mes]
        if vendas_mes.empty:
            continue
        por_cliente = vendas_mes.groupby("CODCLI")["VLVENDALIQUIDA"].sum()
        for valor_cliente in por_cliente:
            faixa = _faixa_cliente(valor_cliente)
            venda_por_faixa_mensal[faixa][mes - 1] += round(float(valor_cliente), 2)

    return {
        "ano": ano,
        "meses": MESES_PT,
        "venda_por_categoria_mensal": venda_por_categoria_mensal,
        "faturamento_mensal": {
            "atual": faturamento_atual,
            "meta": faturamento_meta,
            "ano_anterior": faturamento_ano_anterior if tem_dado_ano_anterior else None,
        },
        "venda_por_faixa_mensal": venda_por_faixa_mensal,
    }
