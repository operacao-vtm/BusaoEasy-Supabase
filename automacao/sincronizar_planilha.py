#!/usr/bin/env python3
"""
BusaoEasy · Sincroniza a planilha de campo (Google Sheets) com o cadastro das TVs.

Roda todo dia às 7h (Manaus) pelo GitHub Actions. Regra: a planilha vence.
  TELA       -> n (nº da TV, chave da tabela busao_bens)
  VEÍCULO    -> onibus  (completa o zero que o Excel come: 414001 -> 0414001)
  LINHA      -> linha
  BOX        -> box     (como está na planilha; "BUS 16" vira "BUS 016")
  TOMBO      -> tombo
  empresa    -> sai do prefixo do ônibus, igual ao site
  OBSERVAÇÕES <data> -> det.obsPlanilha (a observação mais recente, com a data)

Célula vazia ou "-" não apaga nada no sistema. TV que não está na planilha não é tocada.
Fotos, O.S., status da tela e situação do AZSign nunca são alterados.

Uso:
  python3 sincronizar_planilha.py            # só mostra o que mudaria (não grava)
  python3 sincronizar_planilha.py --gravar   # grava no Supabase
Variáveis: SUPABASE_URL, SUPABASE_SERVICE_KEY (secrets do GitHub), PLANILHA_ID.
"""
import csv, io, json, os, re, sys, urllib.parse, urllib.request
from datetime import datetime, timezone

PLANILHA_ID = os.environ.get("PLANILHA_ID", "1pLOd11cT9JN97Od5D58xmhDYcvdpyHbskoKAL2Mk_Ig")
ABAS = {  # nome da aba -> gid
    "EUCATUR": "0", "VEGA": "86839518", "EXPRESSO": "91937490",
    "VIA VERDE": "224765182", "LÍDER": "1600837019", "SÃO PEDRO": "1991686631",
}
EMPRESAS = {"03": "São Pedro", "04": "Eucatur", "05": "Via Verde",
            "06": "Expresso", "09": "Líder", "10": "Vega"}
VAZIO = {"", "-", "--", "—"}

def baixar_aba(gid):
    url = (f"https://docs.google.com/spreadsheets/d/{PLANILHA_ID}/gviz/tq?"
           + urllib.parse.urlencode({"tqx": "out:csv", "gid": gid}))
    with urllib.request.urlopen(url, timeout=60) as r:
        return list(csv.reader(io.StringIO(r.read().decode("utf-8"))))

def limpo(v):
    t = re.sub(r"\s+", " ", str(v or "")).strip()
    return "" if t in VAZIO else t

def norm_onibus(v):
    t = limpo(v)
    return "0" + t if re.fullmatch(r"\d{6}", t) else t

def empresa_do_onibus(v):
    t = norm_onibus(v)
    return EMPRESAS.get(t[:2], "") if re.fullmatch(r"\d{7}", t) else ""

def norm_box(v):
    t = limpo(v)
    m = re.fullmatch(r"(?i)bus\s*(\d+)", t)
    return f"BUS {m.group(1).zfill(3)}" if m else t

def data_da_coluna(titulo):
    """'OBSERVAÇÕES 24.11.2026' ou 'OBSERVAÇÕES 15NOVEMBRO2026' -> '2026-11-24'."""
    t = titulo.upper()
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", t)
    if m:
        d, mes, a = m.groups()
    else:
        meses = ["JANEIRO","FEVEREIRO","MARÇO","ABRIL","MAIO","JUNHO","JULHO",
                 "AGOSTO","SETEMBRO","OUTUBRO","NOVEMBRO","DEZEMBRO"]
        m = re.search(r"(\d{1,2})\s*([A-ZÇ]+)\s*(\d{4})", t.replace("MARCO", "MARÇO"))
        if not m or m.group(2) not in meses:
            return ""
        d, mes, a = m.group(1), str(meses.index(m.group(2)) + 1), m.group(3)
    a = "20" + a if len(a) == 2 else a
    return f"{a}-{int(mes):02d}-{int(d):02d}"

def ler_planilha():
    """Devolve {nº TV: registro} e a lista de avisos."""
    tvs, avisos = {}, []
    for aba, gid in ABAS.items():
        linhas = baixar_aba(gid)
        if not linhas:
            avisos.append(f"[{aba}] aba vazia ou não lida"); continue
        cab = [limpo(c).upper() for c in linhas[0]]
        def col(nome):
            return cab.index(nome) if nome in cab else -1
        iV, iL, iT, iB, iTo = col("VEÍCULO"), col("LINHA"), col("TELA"), col("BOX"), col("TOMBO")
        obs_cols = [(i, data_da_coluna(c)) for i, c in enumerate(cab) if c.startswith("OBSERVA")]
        if min(iV, iT) < 0:
            avisos.append(f"[{aba}] não achei as colunas VEÍCULO/TELA no cabeçalho"); continue
        for k, ln in enumerate(linhas[1:], start=2):
            ln = ln + [""] * (len(cab) - len(ln))
            tela = limpo(ln[iT])
            if not tela and re.fullmatch(r"\d{1,4}", limpo(ln[0])):
                tela = limpo(ln[0])  # às vezes o nº da tela foi escrito na coluna A
                avisos.append(f"[{aba} linha {k}] TELA vazia; usei {tela} da coluna A")
            if not tela:
                if any(limpo(x) for x in ln):
                    avisos.append(f"[{aba} linha {k}] sem nº de TELA, ignorada")
                continue
            if not re.fullmatch(r"\d{1,4}", tela):
                avisos.append(f"[{aba} linha {k}] TELA '{tela}' não é número, ignorada"); continue
            n = str(int(tela))
            reg = {"_aba": aba, "_linha": k}
            onibus = norm_onibus(ln[iV])
            if onibus:
                reg["onibus"] = onibus
                emp = empresa_do_onibus(onibus)
                if emp:
                    reg["empresa"] = emp
                    if emp.upper().replace("Ã", "A").replace("Í", "I") != aba.replace("Ã", "A").replace("Í", "I"):
                        avisos.append(f"[{aba} linha {k}] TV {n}: ônibus {onibus} é da {emp}, mas está na aba {aba}")
                elif not re.fullmatch(r"\d{7}", onibus):
                    avisos.append(f"[{aba} linha {k}] TV {n}: VEÍCULO '{ln[iV]}' fora do padrão")
            for campo, i, f in (("linha", iL, limpo), ("box", iB, norm_box), ("tombo", iTo, limpo)):
                if i >= 0 and f(ln[i]):
                    reg[campo] = f(ln[i])
            # observação: a da coluna mais à direita que estiver preenchida
            for i, data in reversed(obs_cols):
                if limpo(ln[i]):
                    reg["obs"] = {"texto": limpo(ln[i]), "data": data, "aba": aba}
                    break
            if n in tvs:
                o = tvs[n]
                avisos.append(f"TV {n} aparece duas vezes: [{o['_aba']} linha {o['_linha']}] e [{aba} linha {k}]; ficou a segunda")
            tvs[n] = reg
    return tvs, avisos

# ---------------------------------------------------------------------------
# O.S. automática com pedido de material
# Lê a observação mais recente de cada TV. Se ela pede troca de material
# (tela vazada/quebrada, inversor com defeito etc.), abre uma O.S. "Troca de
# material" já em "Requisição de material", com o pedido solicitado.
# Não abre se a TV já tem O.S. aberta, nem duas vezes para a mesma observação.
# ---------------------------------------------------------------------------
AUTOR = "Automação planilha"
# Se a observação diz que já foi resolvido, não abre.
FEITO = re.compile(r"\b(colocad[oa]|substitu[ií]d[oa]|trocad[oa]|corrigid[oa]|refeit[oa]|reaperto|resolvid[oa]|tudo ok)\b", re.I)
REGRAS = [  # (padrão na observação, produto do pedido)
    (r"\btela\b.*\b(vazad|quebrad|trincad|listra|manchad|riscad)|\b(vazad|quebrad|trincad)\w*\b.*\btela\b|\bsem tela\b", "Tela (monitor)"),
    (r"\binversor\b.*\b(defeito|sem sinal|n[ãa]o liga|luz vermelha|queimad|n[ãa]o serve|subu?stitu)|\bsem inversor\b", "Inversor"),
    (r"\bfonte\w*\s+(do\s+)?box\b.*\b(trocar|danificad|queimad)|\b(trocar|falta)\s+fonte\w*\s+(do\s+)?box\b", "Fonte do box"),
    (r"\bfalta\s+fonte\s+do\s+monitor\b|\bfonte\s+do\s+monitor\b.*\b(danificad|queimad|trocar)", "Fonte do monitor"),
    (r"\bnecess[aá]rio\s+(cabo\s+)?hdmi\b|\bnecess[aá]rio\s+cabo\s+de\s+imagem\b", "Cabo HDMI"),
    (r"\bsem tampa\b", "Tampa da tela"),
    (r"\bfalta\s+bus\b", "TV Box (BUS)"),
]

def material_da_obs(texto):
    """Devolve a lista de produtos que a observação pede (vazia se nada)."""
    t = texto.lower()
    itens = []
    for padrao, produto in REGRAS:
        m = re.search(padrao, t)
        if not m:
            continue
        # "colocado tela nova", "trocado tela": a ação já foi feita, salvo se
        # a mesma frase ainda pede outra coisa.
        frase = re.split(r"[.;\n]", t[:m.end()])[-1] + t[m.end():].split(".")[0]
        if FEITO.search(frase) and not re.search(r"necess[aá]ri|falta|sem |defeito|n[ãa]o", frase):
            continue
        if produto not in itens:
            itens.append(produto)
    return itens

CAMPOS = ("onibus", "empresa", "linha", "box", "tombo")

def supabase(metodo, caminho, corpo=None):
    url = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/" + caminho
    chave = os.environ["SUPABASE_SERVICE_KEY"]
    req = urllib.request.Request(url, method=metodo, data=None if corpo is None else json.dumps(corpo).encode(),
        headers={"apikey": chave, "Content-Type": "application/json", "Prefer": "return=minimal"})
    if chave.startswith("eyJ"):   # chave antiga (service_role, JWT); a nova sb_secret_ vai só no apikey
        req.add_header("Authorization", "Bearer " + chave)
    with urllib.request.urlopen(req, timeout=60) as r:
        dados = r.read()
        return json.loads(dados) if dados else None

def main():
    gravar = "--gravar" in sys.argv
    tvs, avisos = ler_planilha()
    print(f"Planilha: {len(tvs)} TVs lidas nas abas {', '.join(ABAS)}")

    atuais = {}
    if os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_KEY"):
        sel = "n," + ",".join(CAMPOS) + ",det"
        for de in range(0, 5000, 1000):
            parte = supabase("GET", f"busao_bens?select={sel}&order=n&offset={de}&limit=1000")
            for r in parte: atuais[str(r["n"])] = r
            if len(parte) < 1000: break
        print(f"Banco: {len(atuais)} TVs em busao_bens")
    elif gravar:
        sys.exit("Faltam SUPABASE_URL e SUPABASE_SERVICE_KEY para gravar.")

    abertas, maior_os = set(), 0
    if atuais:
        for de in range(0, 100000, 1000):
            parte = supabase("GET", f"busao_ocorrencias?select=bem_n,os,status_and,excluida&order=id&offset={de}&limit=1000")
            for r in parte:
                m = re.fullmatch(r"OS-(\d+)", str(r.get("os") or "").strip())
                if m: maior_os = max(maior_os, int(m.group(1)))   # conta as excluídas: número não se reusa
                if not r.get("excluida") and r.get("status_and") != "Encerrada":
                    abertas.add(str(r.get("bem_n")))
            if len(parte) < 1000: break

    mudancas, novas_os, os_puladas = [], [], []
    agora = datetime.now(timezone.utc).isoformat()
    for n, reg in sorted(tvs.items(), key=lambda x: int(x[0])):
        atual = atuais.get(n)
        if atuais and atual is None:
            avisos.append(f"TV {n} está na planilha mas não existe no sistema; ignorada"); continue
        atual = atual or {}
        patch, diffs = {}, []
        for c in CAMPOS:
            if c in reg and str(atual.get(c) or "") != reg[c]:
                patch[c] = reg[c]; diffs.append(f"{c}: '{atual.get(c) or ''}' -> '{reg[c]}'")
        det = atual.get("det") or {}
        if isinstance(det, str):
            try: det = json.loads(det) or {}
            except ValueError: det = {}
        if "obs" in reg and det.get("obsPlanilha") != reg["obs"]:
            det = dict(det); det["obsPlanilha"] = reg["obs"]
            patch["det"] = det; diffs.append(f"obs ({reg['obs']['data'] or 's/ data'}): {reg['obs']['texto'][:70]}")
        itens = material_da_obs(reg["obs"]["texto"]) if "obs" in reg else []
        ja = det.get("osPlanilha") or {}
        if itens and not (ja.get("data") == reg["obs"]["data"] and ja.get("texto") == reg["obs"]["texto"]):
            if n in abertas:
                os_puladas.append(f"TV {n}: já tem O.S. aberta ({', '.join(itens)})")
            else:
                maior_os += 1
                num = f"OS-{maior_os:04d}"
                ob = reg["obs"]
                data_br = "/".join(reversed(ob["data"].split("-"))) if ob["data"] else "sem data"
                novas_os.append({
                    "id": f"oc_{int(datetime.now().timestamp() * 1000) + len(novas_os)}",
                    "bem_n": n, "os": num, "tipo": "Troca de material",
                    "nc": f"Planilha de campo ({ob['aba']}, {data_br}): {ob['texto']}",
                    "data_abertura": agora[:10], "pri": "Normal",
                    "status_and": "Aberta", "status_sol": "Requisição de material",
                    "aguardando_peca": True, "pausa_inicio": agora, "ms_pausado": 0,
                    "responsavel": "", "aberta_por": AUTOR, "criada_em": agora,
                    "pedido": {"itens": [{"produto": p, "qtd": 1, "unidade": "un"} for p in itens],
                               "situacao": "solicitado", "solicitadoEm": agora, "solicitadoPor": AUTOR,
                               "compradoEm": "", "compradoPor": ""},
                    "excluida": False, "atualizado_em": agora,
                })
                det = dict(det); det["osPlanilha"] = {"data": ob["data"], "texto": ob["texto"], "os": num}
                patch["det"] = det
                diffs.append(f"abre {num}: {', '.join(itens)}")
        if patch:
            patch["atualizado_em"] = agora   # faz os aparelhos baixarem a mudança
            mudancas.append((n, patch, diffs))

    print(f"\n{len(mudancas)} TVs com mudança:")
    for n, _, diffs in mudancas:
        print(f"  TV {n}: " + " | ".join(diffs))
    print(f"\n{len(novas_os)} O.S. de material a abrir:")
    for o in novas_os:
        print(f"  TV {o['bem_n']} · {o['os']} · " + ", ".join(i["produto"] for i in o["pedido"]["itens"]) + f" · {o['nc'][:90]}")
    for t in os_puladas:
        print("  (não abriu) " + t)
    if avisos:
        print(f"\n{len(avisos)} avisos:")
        for a in avisos: print("  - " + a)

    if not gravar:
        print("\nPrévia apenas. Nada foi gravado (use --gravar)."); return
    erros = 0
    # Primeiro as O.S.; a TV só fica marcada (det.osPlanilha) se a O.S. entrou.
    falhou = set()
    for o in novas_os:
        try:
            supabase("POST", "busao_ocorrencias", o)
        except Exception as e:
            erros += 1; falhou.add(o["bem_n"]); print(f"ERRO ao abrir {o['os']} da TV {o['bem_n']}: {e}")
    for n, patch, _ in mudancas:
        if n in falhou and isinstance(patch.get("det"), dict):
            patch["det"] = {k: v for k, v in patch["det"].items() if k != "osPlanilha"}
        try:
            supabase("PATCH", f"busao_bens?n=eq.{urllib.parse.quote(n)}", patch)
        except Exception as e:
            erros += 1; print(f"ERRO ao gravar TV {n}: {e}")
    print(f"\nGravadas as TVs e {len(novas_os) - len(falhou)} de {len(novas_os)} O.S. Erros: {erros}.")
    if erros: sys.exit(1)

if __name__ == "__main__":
    main()
