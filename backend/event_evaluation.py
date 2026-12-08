"""Regras de antecipação de falhas da bomba (Desafio SESI / HIGRA).

O motor reproduz as leituras minuto a minuto, em ordem cronológica, e em cada
instante usa somente a leitura atual e as anteriores. Nenhuma regra consulta a
coluna Alarme, a aba Eventos ou leituras futuras: esses dados servem apenas
para medir, depois, se o aviso veio antes do alarme da HIGRA.

Toda regra tem os três ingredientes pedidos no desafio:
  1. comparação com o normal daquela bomba (referência por hora do dia);
  2. uma janela de tempo (média ou mediana de um período, nunca uma leitura só);
  3. persistência (a condição precisa se manter antes de virar aviso).
"""

from collections import deque
from datetime import date, datetime, timedelta
import json
import math
import threading

import database

# ---------------------------------------------------------------------------
# Parâmetros gerais
# ---------------------------------------------------------------------------
DEFAULT_BASELINE_DAYS = 8  # sem escolha do usuário: os 8 primeiros dias com dados
MIN_BASELINE_READINGS = 720  # pelo menos ~12 horas com a bomba ligada
FALSE_ALARM_LIMIT = 2
STUCK_READINGS = 30  # leituras idênticas seguidas = sensor travado
MIN_READINGS_PER_HOUR = 15  # menos que isso: a hora não recebe nota

ROTATION = "Rotacao (rpm)"
ALARM = "Alarme"
FLOW = "Vazao (m³/h)"
CURRENT = "CorrenteMedia (A)"
POWER = "PotenciaAtivaMedia (kW)"
EFFICIENCY = "Rendimento (%)"
PRESSURE = "PressaoRecalque (mca)"
RADIAL = "TemperaturaRadial (°C)"
AXIAL = "TemperaturaAxial (°C)"
VIBRATION = "VibracaoAxial (mm/s)"
PHASES = ("R", "S", "T")
VOLTAGE = {p: f"Tensao{p} (V)" for p in PHASES}
PHASE_CURRENT = {p: f"Corrente{p} (A)" for p in PHASES}
STATOR = {p: f"TemperaturaEstatorFase{p} (°C)" for p in PHASES}

# Sinais da nota de saúde, com peso de 0 a 10 (Entrega 1 do template).
SIGNALS = {
    VIBRATION: {
        "nome": "Vibração axial",
        "unidade": "mm/s",
        "peso": 10,
        "motivo": "Indica peça mecânica se desgastando (rolamento, rotor, cavitação).",
    },
    RADIAL: {
        "nome": "Temperatura do mancal radial",
        "unidade": "°C",
        "peso": 10,
        "motivo": "Rolamento gasto esquenta antes de travar a bomba.",
    },
    AXIAL: {
        "nome": "Temperatura do mancal axial",
        "unidade": "°C",
        "peso": 6,
        "motivo": "Comparada com a radial, mostra se um mancal se descolou do outro.",
    },
    EFFICIENCY: {
        "nome": "Rendimento",
        "unidade": "%",
        "peso": 7,
        "motivo": "Queda de rendimento é energia gasta à toa (rotor ou entupimento).",
    },
    FLOW: {
        "nome": "Vazão",
        "unidade": "m³/h",
        "peso": 6,
        "motivo": "Menos água entregue; varia com a carga, por isso o peso é médio.",
    },
    CURRENT: {
        "nome": "Corrente média",
        "unidade": "A",
        "peso": 6,
        "motivo": "Mais esforço do motor; varia com a carga, por isso o peso é médio.",
    },
    PRESSURE: {
        "nome": "Pressão de recalque",
        "unidade": "mca",
        "peso": 5,
        "motivo": "Oscilação ou queda indica problema hidráulico.",
    },
    STATOR["R"]: {
        "nome": "Temperatura do estator R",
        "unidade": "°C",
        "peso": 5,
        "motivo": "Aquecimento do enrolamento do motor.",
    },
    STATOR["S"]: {
        "nome": "Temperatura do estator S",
        "unidade": "°C",
        "peso": 5,
        "motivo": "Aquecimento do enrolamento do motor.",
    },
    STATOR["T"]: {
        "nome": "Temperatura do estator T",
        "unidade": "°C",
        "peso": 5,
        "motivo": "Aquecimento do enrolamento do motor.",
    },
    VOLTAGE["R"]: {
        "nome": "Tensão R",
        "unidade": "V",
        "peso": 3,
        "motivo": "Vem da rede; sozinha não é defeito da bomba, por isso pesa pouco.",
    },
    VOLTAGE["S"]: {
        "nome": "Tensão S",
        "unidade": "V",
        "peso": 3,
        "motivo": "Vem da rede; sozinha não é defeito da bomba, por isso pesa pouco.",
    },
    VOLTAGE["T"]: {
        "nome": "Tensão T",
        "unidade": "V",
        "peso": 3,
        "motivo": "Vem da rede; sozinha não é defeito da bomba, por isso pesa pouco.",
    },
}
# Sinais que entram nas regras ou na nota e por isso são vigiados contra travamento.
WATCHED = list(dict.fromkeys([*SIGNALS, *PHASE_CURRENT.values()]))
# Outros sinais mostrados na tabela do normal (sem peso na nota).
EXTRA_TABLE = {
    POWER: {"nome": "Potência ativa média", "unidade": "kW"},
    ROTATION: {"nome": "Rotação", "unidade": "rpm"},
    PHASE_CURRENT["R"]: {"nome": "Corrente R", "unidade": "A"},
    PHASE_CURRENT["S"]: {"nome": "Corrente S", "unidade": "A"},
    PHASE_CURRENT["T"]: {"nome": "Corrente T", "unidade": "A"},
}

# Limites fixos de alarme usados só para estimar "quantos dias até o alarme".
# São parâmetros ajustáveis e devem ser confirmados com a HIGRA.
ALARM_LIMITS = {
    "mancal": {
        "sinal": RADIAL,
        "nome": "temperatura do mancal radial",
        "limite": 55.0,
        "unidade": "°C",
        "direcao": "sobe",
    },
    "rotor": {
        "sinal": "vazao_relativa",
        "nome": "vazão em relação ao normal do horário",
        "limite": 0.88,
        "unidade": "× normal",
        "direcao": "desce",
    },
}

# ---------------------------------------------------------------------------
# Regras (Entrega 2 do template)
# ---------------------------------------------------------------------------
RULES = {
    "cavitacao": {
        "id": "R1",
        "nome": "Cavitação",
        "zona": "impulsor",
        "sinais": "Vibração axial, pressão de recalque",
        "condicao": "Mediana da vibração ≥ 1,3 × o normal do horário E vibração subindo rápido "
        "(mediana de 5 min pelo menos 0,4 mm/s acima da média da última hora) "
        "E pressão de recalque variando ≥ 2 mca dentro de 10 min",
        "janela": "Mediana de 5 min (vibração), média de 60 min e faixa de 10 min (pressão)",
        "persistencia": "3 minutos seguidos",
        "desconto": "35 pontos",
        "mensagem": "Possível cavitação: vibração subindo rápido com pressão oscilando. "
        "Verificar nível e pressão na sucção e reduzir a carga se possível.",
        "apaga": "Após 30 min seguidos sem a condição",
        "persist_min": 2,
        "clear_min": 30,
    },
    "eletrico": {
        "id": "R2",
        "nome": "Desbalanceamento elétrico",
        "zona": "motor",
        "sinais": "Tensão, corrente e temperatura do estator por fase",
        "condicao": "Tensão de uma fase ≥ 2,5 V abaixo da média das outras duas, além do normal, "
        "E (temperatura do estator dessa fase ≥ 1 °C acima das outras, além do normal, "
        "OU corrente dessa fase ≥ 2 % acima das outras, além do normal)",
        "janela": "Média dos últimos 15 min",
        "persistencia": "15 minutos seguidos",
        "desconto": "25 pontos",
        "mensagem": "Uma fase chegando fraca e esquentando o motor. "
        "Verificar alimentação, conexões e fusíveis da fase indicada.",
        "apaga": "Após 1 hora seguida sem a condição",
        "persist_min": 15,
        "clear_min": 60,
    },
    "mancal": {
        "id": "R3",
        "nome": "Mancal esquentando",
        "zona": "mancal",
        "sinais": "Temperatura radial, temperatura axial, vibração axial",
        "condicao": "Diferença radial − axial ≥ 1,5 °C acima do normal E subindo "
        "(maior que 3 h antes) E vibração ≥ 8 % acima do normal do horário",
        "janela": "Médias das últimas 6 h",
        "persistencia": "3 horas seguidas",
        "desconto": "20 pontos + 10 a cada 5 °C de diferença acima do normal (máx. 40)",
        "mensagem": "Rolamento esquentando e vibrando mais a cada dia. "
        "Programar inspeção e lubrificação/troca do rolamento o quanto antes.",
        "apaga": "Após 6 horas seguidas sem a condição",
        "persist_min": 180,
        "clear_min": 360,
    },
    "rotor": {
        "id": "R4",
        "nome": "Bomba fazendo força à toa",
        "zona": "rotor",
        "sinais": "Vazão, corrente média, rendimento",
        "condicao": "Vazão por corrente (ambas comparadas ao normal do horário) ≤ 97 % "
        "E rendimento ≥ 1 ponto abaixo do normal do horário",
        "janela": "Médias das últimas 24 h",
        "persistencia": "24 horas seguidas",
        "desconto": "15 pontos + 2 por ponto de rendimento perdido além de 1 (máx. 25)",
        "mensagem": "Bomba puxando mais energia para mover menos água. "
        "Verificar rotor (desgaste) e tubulação (entupimento).",
        "apaga": "Após 6 horas seguidas sem a condição",
        "persist_min": 1440,
        "clear_min": 360,
    },
}
RULE_ORDER = ["cavitacao", "eletrico", "mancal", "rotor"]

# Eventos da amostra, usados só se a planilha importada não trouxer a aba Eventos.
DEFAULT_EVENTS = [
    {
        "id": "E1",
        "tipo": "cavitacao",
        "nome": "Cavitação",
        "inicio": "2026-06-09T14:10:00",
        "fim": "2026-06-09T14:38:00",
        "alarme": "2026-06-09T14:29:00",
    },
    {
        "id": "E2",
        "tipo": "eletrico",
        "nome": "Problema elétrico (desbalanceamento de fase)",
        "inicio": "2026-06-11T09:00:00",
        "fim": "2026-06-11T12:30:00",
        "alarme": "2026-06-11T12:03:00",
    },
    {
        "id": "E3",
        "tipo": "mancal",
        "nome": "Problema no mancal",
        "inicio": "2026-06-12T08:00:00",
        "fim": "2026-06-15T16:29:00",
        "alarme": "2026-06-15T09:32:00",
    },
    {
        "id": "E4",
        "tipo": "rotor",
        "nome": "Desgaste do rotor / entupimento",
        "inicio": "2026-06-20T00:00:00",
        "fim": "2026-06-30T23:59:00",
        "alarme": "2026-06-27T06:56:00",
    },
]
# Quanto antes do início do evento um aviso ainda é associado a ele.
EVENT_LEAD = {
    "cavitacao": timedelta(hours=1),
    "eletrico": timedelta(hours=6),
    "mancal": timedelta(days=3),
    "rotor": timedelta(days=7),
}


def public_rules():
    """Catálogo das regras no formato do template (sem detalhes internos)."""
    keys = (
        "id",
        "nome",
        "zona",
        "sinais",
        "condicao",
        "janela",
        "persistencia",
        "desconto",
        "mensagem",
        "apaga",
    )
    return [{"tipo": kind, **{k: RULES[kind][k] for k in keys}} for kind in RULE_ORDER]


SCORE_FORMULA = (
    "Nota = 100 − desconto de cada sinal fora da faixa normal − desconto de cada regra ativa "
    "(limitada entre 0 e 100). Desconto do sinal = peso × (desvio ÷ variação normal), "
    "só quando o desvio passa da variação normal, até 3 × peso. O desvio é a média da hora "
    "menos o normal daquele horário."
)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _num(value):
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _std(values, center):
    values = [v for v in values if v is not None]
    if len(values) < 2:
        return None
    return math.sqrt(sum((v - center) ** 2 for v in values) / len(values))


def _iso(moment):
    return moment.isoformat(timespec="minutes") if moment else None


def _fmt(value, digits=1):
    if value is None:
        return "—"
    return f"{value:.{digits}f}".replace(".", ",")


def _alarm_flag(value):
    try:
        return 1 if float(str(value).replace(",", ".")) > 0 else 0
    except (TypeError, ValueError):
        return 0


def _br(iso_day):
    return "/".join(reversed(iso_day.split("-")))


def _operating(values):
    rotation = _num(values.get(ROTATION))
    return rotation is not None and rotation > 0


class _Window:
    """Janela de tempo com soma acumulada (média em tempo constante)."""

    def __init__(self, span):
        self.span = span
        self.items = deque()
        self.sums = {}
        self.counts = {}

    def clear(self):
        self.items.clear()
        self.sums.clear()
        self.counts.clear()

    def add(self, moment, values):
        self.items.append((moment, values))
        for key, value in values.items():
            if value is not None:
                self.sums[key] = self.sums.get(key, 0.0) + value
                self.counts[key] = self.counts.get(key, 0) + 1
        limit = moment - self.span
        while self.items and self.items[0][0] <= limit:
            _, old = self.items.popleft()
            for key, value in old.items():
                if value is not None:
                    self.sums[key] -= value
                    self.counts[key] -= 1

    def mean(self, key, minimum=1):
        count = self.counts.get(key, 0)
        return self.sums[key] / count if count >= minimum else None

    def values(self, key):
        return [v[key] for _, v in self.items if v.get(key) is not None]

    def __len__(self):
        return len(self.items)


def _median(values):
    values = sorted(values)
    if not values:
        return None
    middle = len(values) // 2
    return (
        values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
    )


# ---------------------------------------------------------------------------
# Referência ("normal" da bomba) — Entrega 1
# ---------------------------------------------------------------------------
def _derived(values, ref=None, hour=None):
    """Indicadores derivados de uma leitura (comparações entre fases e mancais)."""
    out = {}
    for p in PHASES:
        others = [q for q in PHASES if q != p]
        v = _num(values.get(VOLTAGE[p]))
        vo = _mean([_num(values.get(VOLTAGE[q])) for q in others])
        out[f"vgap_{p}"] = v - vo if v is not None and vo is not None else None
        i = _num(values.get(PHASE_CURRENT[p]))
        io = _mean([_num(values.get(PHASE_CURRENT[q])) for q in others])
        out[f"irat_{p}"] = i / io if i is not None and io else None
        t = _num(values.get(STATOR[p]))
        to = _mean([_num(values.get(STATOR[q])) for q in others])
        out[f"tgap_{p}"] = t - to if t is not None and to is not None else None
    radial, axial = _num(values.get(RADIAL)), _num(values.get(AXIAL))
    out["bgap"] = radial - axial if radial is not None and axial is not None else None
    if ref is not None:
        normal = ref["hourly"].get(hour, ref["overall"])
        flow, current = _num(values.get(FLOW)), _num(values.get(CURRENT))
        qn, cn = normal.get(FLOW), normal.get(CURRENT)
        qrel = flow / qn if flow is not None and qn else None
        crel = current / cn if current is not None and cn else None
        out["qrel"] = qrel
        out["eff"] = qrel / crel if qrel is not None and crel else None
        eff, en = _num(values.get(EFFICIENCY)), normal.get(EFFICIENCY)
        out["rdiff"] = eff - en if eff is not None and en is not None else None
        vib, vn = _num(values.get(VIBRATION)), normal.get(VIBRATION)
        out["vrel"] = vib / vn if vib is not None and vn else None
    return out


def default_period(rows):
    """Período normal padrão: os primeiros dias com a bomba ligada."""
    operating = [t for t, v in rows if _operating(v)]
    if not operating:
        raise ValueError("Não há leituras com a bomba ligada.")
    first = operating[0].date()
    return first.isoformat(), (
        first + timedelta(days=DEFAULT_BASELINE_DAYS - 1)
    ).isoformat()


def build_reference(rows, start, end):
    chosen = [
        (t, v)
        for t, v in rows
        if start <= t.date().isoformat() <= end and _operating(v)
    ]
    if len(chosen) < MIN_BASELINE_READINGS:
        raise ValueError(
            f"O período de {_br(start)} a {_br(end)} tem {len(chosen)} leituras com a bomba ligada. "
            f"Escolha um intervalo com pelo menos {MIN_BASELINE_READINGS} (cerca de 12 horas de operação)."
        )
    keys = list(dict.fromkeys([*SIGNALS, *EXTRA_TABLE, *PHASE_CURRENT.values()]))
    derived_keys = [
        *(f"{k}_{p}" for k in ("vgap", "irat", "tgap") for p in PHASES),
        "bgap",
    ]
    buckets = {}
    for moment, values in chosen:
        bucket = buckets.setdefault(moment.hour, {})
        merged = {**{k: _num(values.get(k)) for k in keys}, **_derived(values)}
        for key, value in merged.items():
            if value is not None:
                bucket.setdefault(key, []).append(value)
    overall = {}
    for key in [*keys, *derived_keys]:
        overall[key] = _mean([v for b in buckets.values() for v in b.get(key, [])])
    hourly = {}
    for hour in range(24):
        bucket = buckets.get(hour)
        if not bucket:
            continue
        hourly[hour] = {
            key: (_mean(bucket.get(key, [])) if bucket.get(key) else overall[key])
            for key in [*keys, *derived_keys]
        }
    # Variação normal = 3 × desvio-padrão das leituras em torno do normal do horário.
    variation, table = {}, []
    for key in keys:
        residuals, raw = [], []
        for moment, values in chosen:
            value = _num(values.get(key))
            if value is None:
                continue
            raw.append(value)
            base = hourly.get(moment.hour, overall).get(key)
            if base is not None:
                residuals.append(value - base)
        if not raw:
            continue
        spread = _std(residuals, 0.0) if residuals else None
        variation[key] = 3 * spread if spread else None
        info = SIGNALS.get(key) or EXTRA_TABLE.get(key)
        table.append(
            {
                "sinal": key,
                "nome": info["nome"],
                "unidade": info["unidade"],
                "media": sum(raw) / len(raw),
                "minimo": min(raw),
                "maximo": max(raw),
                "variacao": variation[key],
                "peso": SIGNALS.get(key, {}).get("peso"),
                "motivo_peso": SIGNALS.get(key, {}).get(
                    "motivo", "Usado apenas como contexto."
                ),
                "leituras": len(raw),
            }
        )
    table.sort(key=lambda item: -(item["peso"] or 0))
    missing = [h for h in range(24) if h not in hourly]
    return {
        "inicio": start,
        "fim": end,
        "leituras": len(chosen),
        "horas_sem_dado": missing,
        "hourly": hourly,
        "overall": overall,
        "variation": variation,
        "table": table,
    }


# ---------------------------------------------------------------------------
# Replay cronológico — Entrega 3
# ---------------------------------------------------------------------------
class _Rule:
    """Persistência e encerramento de um aviso, medidos em tempo real."""

    def __init__(self, kind):
        self.kind = kind
        self.persist = timedelta(minutes=RULES[kind]["persist_min"])
        self.clear = timedelta(minutes=RULES[kind]["clear_min"])
        self.since = None
        self.clear_since = None
        self.alert = None

    def reset_streak(self):
        self.since = None

    def update(self, condition, moment):
        """Devolve 'abriu' ou 'fechou' quando o estado do aviso muda."""
        if condition:
            self.clear_since = None
            if self.since is None:
                self.since = moment
            if self.alert is None and moment - self.since >= self.persist:
                return "abriu"
        else:
            self.since = None
            if self.alert is not None:
                self.clear_since = self.clear_since or moment
                if moment - self.clear_since >= self.clear:
                    return "fechou"
        return None


def _rule_discount(kind, details):
    if kind == "cavitacao":
        return 35
    if kind == "eletrico":
        return 25
    if kind == "mancal":
        excess = max(0.0, details.get("excesso_gap", 0.0))
        return min(40, 20 + 10 * int(excess // 5))
    if kind == "rotor":
        loss = max(0.0, details.get("perda_rendimento", 0.0) - 1.0)
        return min(25, 15 + 2 * int(round(loss)))
    return 25


def simulate(rows, ref):
    """Executa as regras sobre as leituras em ordem e devolve tudo o que a tela usa."""
    short = _Window(timedelta(minutes=5))
    pressure10 = _Window(timedelta(minutes=10))
    hour60 = _Window(timedelta(minutes=60))
    elec15 = _Window(timedelta(minutes=15))
    bear6h = _Window(timedelta(hours=6))
    day24 = _Window(timedelta(hours=24))
    gap_history = deque()  # (momento, média 6 h da diferença radial-axial)
    rules = {kind: _Rule(kind) for kind in RULE_ORDER}
    # As regras só começam depois do período normal: antes dele o sistema ainda está aprendendo.
    rules_start = datetime.fromisoformat(ref["fim"]) + timedelta(days=1)
    alerts, quality, gaps, timeline = [], [], [], []
    stuck = {}  # sinal -> {"valor", "repeticoes", "inicio", "evento"}
    spikes = []
    pending_spike = None
    pending_values = {}
    previous_values = None
    started_at = None
    last_moment = None
    hour_key, hour_rows, hour_rules, hour_alarm = None, [], set(), 0
    off_since = None
    off_periods = []
    last_details = {}

    def variation(key):
        return ref["variation"].get(key)

    def normal(hour, key):
        return ref["hourly"].get(hour, ref["overall"]).get(key)

    def close_hour():
        nonlocal hour_rows, hour_rules, hour_alarm
        if hour_key is None:
            return
        operating = [(t, v) for t, v in hour_rows if _operating(v)]
        flagged = {(t, k) for t, k in spikes}
        point = {
            "hora": _iso(hour_key),
            "operando": len(operating) >= MIN_READINGS_PER_HOUR,
            "leituras": len(operating),
            "alarme_higra": hour_alarm,
            "regras": [],
            "sinais": [],
            "nota": None,
            "medias": {},
        }
        if point["operando"]:
            discounts = []
            for key, info in SIGNALS.items():
                values = [
                    _num(v.get(key))
                    for t, v in operating
                    if (t, key) not in flagged and not v.get("_stuck_" + key)
                ]
                avg = _mean(values)
                base, spread = normal(hour_key.hour, key), variation(key)
                if avg is None or base is None or not spread:
                    continue
                point["medias"][key] = round(avg, 3)
                deviation = avg - base
                ratio = abs(deviation) / spread
                if ratio > 1:
                    points = round(info["peso"] * min(3.0, ratio), 1)
                    discounts.append(
                        {
                            "sinal": info["nome"],
                            "chave": key,
                            "desconto": points,
                            "media": round(avg, 2),
                            "normal": round(base, 2),
                            "variacao": round(spread, 2),
                            "direcao": "acima" if deviation > 0 else "abaixo",
                        }
                    )
            flow_rel = _mean(
                [_derived(v, ref, t.hour).get("qrel") for t, v in operating]
            )
            point["medias"]["vazao_relativa"] = round(flow_rel, 4) if flow_rel else None
            rule_points = []
            for kind in sorted(hour_rules, key=RULE_ORDER.index):
                details = last_details.get(kind, {})
                rule_points.append(
                    {
                        "tipo": kind,
                        "id": RULES[kind]["id"],
                        "nome": RULES[kind]["nome"],
                        "desconto": _rule_discount(kind, details),
                    }
                )
            total = sum(d["desconto"] for d in discounts) + sum(
                r["desconto"] for r in rule_points
            )
            point["nota"] = int(round(max(0.0, min(100.0, 100 - total))))
            point["sinais"] = sorted(discounts, key=lambda d: -d["desconto"])
            point["regras"] = rule_points
        timeline.append(point)
        hour_rows, hour_rules, hour_alarm = (
            [],
            {k for k in hour_rules if rules[k].alert},
            0,
        )

    for moment, values in rows:
        # ---- falha de comunicação: trecho sem linhas -------------------------
        if last_moment is not None and moment - last_moment > timedelta(
            minutes=1, seconds=30
        ):
            minutes = int((moment - last_moment).total_seconds() // 60) - 1
            gaps.append(
                {
                    "inicio": _iso(last_moment + timedelta(minutes=1)),
                    "fim": _iso(moment - timedelta(minutes=1)),
                    "minutos": minutes,
                }
            )
            for window in (short, pressure10, hour60, elec15):
                window.clear()
            for kind in ("cavitacao", "eletrico"):
                rules[kind].reset_streak()
            pending_spike = None
            previous_values = None
        last_moment = moment

        current_hour = moment.replace(minute=0, second=0, microsecond=0)
        if hour_key is not None and current_hour != hour_key:
            close_hour()
        hour_key = current_hour
        hour_alarm = max(hour_alarm, _alarm_flag(values.get(ALARM)))

        # ---- bomba desligada: nenhuma regra roda -----------------------------
        if not _operating(values):
            if off_since is None:
                off_since = moment
            hour_rows.append((moment, values))
            for window in (short, pressure10, hour60, elec15):
                window.clear()
            for kind in ("cavitacao", "eletrico"):
                rules[kind].reset_streak()
            pending_spike = None
            previous_values = None
            continue
        if off_since is not None:
            off_periods.append(
                {"inicio": _iso(off_since), "fim": _iso(moment - timedelta(minutes=1))}
            )
            off_since = None
            started_at = moment

        # ---- sensor travado: valor idêntico por muitas leituras -------------
        values = dict(values)
        for key in WATCHED:
            value = _num(values.get(key))
            state = stuck.get(key)
            if value is None:
                continue
            if state and state["valor"] == value:
                state["repeticoes"] += 1
            else:
                if state and state.get("evento"):
                    state["evento"]["fim"] = _iso(moment - timedelta(minutes=1))
                state = stuck[key] = {
                    "valor": value,
                    "repeticoes": 1,
                    "inicio": moment,
                    "evento": None,
                }
            if state["repeticoes"] >= STUCK_READINGS:
                if state["evento"] is None:
                    state["evento"] = {
                        "tipo": "sensor_travado",
                        "sinal": key,
                        "nome": (SIGNALS.get(key) or EXTRA_TABLE.get(key, {})).get(
                            "nome", key
                        ),
                        "valor": value,
                        "inicio": _iso(state["inicio"]),
                        "fim": None,
                        "detectado_em": _iso(moment),
                    }
                    quality.append(state["evento"])
                values["_stuck_" + key] = True
                values[key] = None  # o dado deixa de ser confiável

        # ---- pico isolado: confirmado quando a leitura seguinte volta ao normal
        if pending_spike is not None:
            spike_moment, spike_keys = pending_spike
            for key in spike_keys:
                value, base, spread = (
                    _num(values.get(key)),
                    normal(moment.hour, key),
                    variation(key),
                )
                if (
                    value is not None
                    and base is not None
                    and spread
                    and abs(value - base) <= 2 * spread
                ):
                    spikes.append((spike_moment, key))
                    quality.append(
                        {
                            "tipo": "pico_isolado",
                            "sinal": key,
                            "nome": SIGNALS[key]["nome"],
                            "inicio": _iso(spike_moment),
                            "fim": _iso(spike_moment),
                            "valor": pending_values.get(key),
                        }
                    )
            pending_spike = None
        # Uma leitura só é "pico isolado" se a anterior e a seguinte estiverem normais.
        # Logo após a partida da bomba os valores ainda estão estabilizando: não conta.
        suspicious = []
        warmed_up = started_at is None or moment - started_at >= timedelta(minutes=10)
        for key in SIGNALS:
            value, base, spread = (
                _num(values.get(key)),
                normal(moment.hour, key),
                variation(key),
            )
            previous = _num(previous_values.get(key)) if previous_values else None
            if (
                warmed_up
                and value is not None
                and base is not None
                and spread
                and previous is not None
                and abs(value - base) > 4 * spread
                and abs(previous - base) <= 2 * spread
            ):
                suspicious.append(key)
        if suspicious:
            pending_spike = (moment, suspicious)
            pending_values = {k: values.get(k) for k in suspicious}
        previous_values = values

        hour_rows.append((moment, values))
        derived = _derived(values, ref, moment.hour)
        vib, press = _num(values.get(VIBRATION)), _num(values.get(PRESSURE))
        short.add(moment, {"vib": vib})
        pressure10.add(moment, {"p": press})
        hour60.add(moment, {"vib": vib})
        elec15.add(
            moment,
            {k: derived[k] for k in derived if k[:4] in ("vgap", "irat", "tgap")},
        )
        bear6h.add(moment, {"bgap": derived["bgap"], "vrel": derived["vrel"]})
        day24.add(moment, {"eff": derived["eff"], "rdiff": derived["rdiff"]})
        hour = moment.hour

        # ---- R1 cavitação ----------------------------------------------------
        med5 = _median(short.values("vib")) if len(short) >= 4 else None
        mean60 = hour60.mean("vib", minimum=30)
        pvals = pressure10.values("p")
        prange = max(pvals) - min(pvals) if len(pvals) >= 8 else None
        vib_normal = normal(hour, VIBRATION)
        cav = bool(
            med5 is not None
            and mean60 is not None
            and prange is not None
            and vib_normal
            and med5 >= 1.3 * vib_normal
            and med5 - mean60 >= 0.4
            and prange >= 2.0
        )
        last_details["cavitacao"] = {
            "texto": f"Vibração (mediana 5 min) {_fmt(med5, 2)} mm/s, normal {_fmt(vib_normal, 2)} mm/s; "
            f"média da última hora {_fmt(mean60, 2)} mm/s; pressão variou {_fmt(prange)} mca em 10 min."
        }

        # ---- R2 desbalanceamento elétrico (fase a fase) ----------------------
        elec, elec_phase = False, None
        if len(elec15) >= 10:
            for p in PHASES:
                base = ref["hourly"].get(hour, ref["overall"])
                vgap, tgap, irat = (
                    elec15.mean(f"vgap_{p}", 10),
                    elec15.mean(f"tgap_{p}", 10),
                    elec15.mean(f"irat_{p}", 10),
                )
                if None in (vgap, base.get(f"vgap_{p}")):
                    continue
                voltage_low = vgap <= base[f"vgap_{p}"] - 2.5
                hot = (
                    tgap is not None
                    and base.get(f"tgap_{p}") is not None
                    and tgap >= base[f"tgap_{p}"] + 1.0
                )
                pulls = (
                    irat is not None
                    and base.get(f"irat_{p}")
                    and irat >= base[f"irat_{p}"] * 1.02
                )
                if voltage_low and (hot or pulls):
                    elec, elec_phase = True, p
                    last_details["eletrico"] = {
                        "fase": p,
                        "texto": f"Fase {p}: tensão {_fmt(vgap)} V em relação às outras (normal {_fmt(base[f'vgap_{p}'])} V); "
                        f"estator {_fmt(tgap)} °C acima das outras (normal {_fmt(base.get(f'tgap_{p}'))} °C); "
                        f"corrente {_fmt((irat or 0) * 100, 1)} % das outras (normal {_fmt((base.get(f'irat_{p}') or 0) * 100, 1)} %).",
                    }
                    break

        # ---- R3 mancal --------------------------------------------------------
        bgap6 = bear6h.mean("bgap", minimum=180)
        vrel6 = bear6h.mean("vrel", minimum=180)
        bearing = False
        rising = None
        if bgap6 is not None:
            gap_history.append((moment, bgap6))
            while gap_history and moment - gap_history[0][0] > timedelta(
                hours=3, minutes=5
            ):
                gap_history.popleft()
            older = [g for t, g in gap_history if moment - t >= timedelta(hours=3)]
            rising = older and bgap6 > older[-1]
            base_gap = ref["overall"].get("bgap") or 0.0
            bearing = bool(
                rising
                and vrel6 is not None
                and bgap6 >= base_gap + 1.5
                and vrel6 >= 1.08
            )
            last_details["mancal"] = {
                "excesso_gap": bgap6 - base_gap,
                "texto": f"Radial − axial (média 6 h) {_fmt(bgap6)} °C, normal {_fmt(base_gap)} °C, "
                f"{'subindo' if rising else 'estável'}; vibração {_fmt((vrel6 or 0) * 100, 0)} % do normal do horário.",
            }

        # ---- R4 rotor / entupimento -------------------------------------------
        eff24 = day24.mean("eff", minimum=600)
        rdiff24 = day24.mean("rdiff", minimum=600)
        rotor = bool(
            eff24 is not None
            and rdiff24 is not None
            and eff24 <= 0.97
            and rdiff24 <= -1.0
        )
        if eff24 is not None:
            last_details["rotor"] = {
                "perda_rendimento": -(rdiff24 or 0.0),
                "texto": f"Vazão por corrente (média 24 h) {_fmt(eff24 * 100, 1)} % do normal; "
                f"rendimento {_fmt(rdiff24)} pontos em relação ao normal do horário.",
            }

        if moment < rules_start:
            continue
        for kind, condition in (
            ("cavitacao", cav),
            ("eletrico", elec),
            ("mancal", bearing),
            ("rotor", rotor),
        ):
            rule = rules[kind]
            change = rule.update(condition, moment)
            if change == "abriu":
                details = last_details.get(kind, {})
                rule.alert = {
                    "id": f"A{len(alerts) + 1}",
                    "tipo": kind,
                    "regra": RULES[kind]["id"],
                    "nome": RULES[kind]["nome"],
                    "falha": RULES[kind]["nome"],
                    "zona": RULES[kind]["zona"],
                    "sinais": RULES[kind]["sinais"],
                    "inicio_condicao": _iso(rule.since),
                    "confirmado_em": _iso(moment),
                    "encerrado_em": None,
                    "mensagem": RULES[kind]["mensagem"],
                    "previsto": RULES[kind]["condicao"],
                    "valores": details.get("texto", ""),
                    "desconto": _rule_discount(kind, details),
                }
                alerts.append(rule.alert)
            elif change == "fechou":
                rule.alert["encerrado_em"] = _iso(moment)
                rule.alert = None
                rule.clear_since = None
            if rule.alert is not None:
                hour_rules.add(kind)
                rule.alert["desconto"] = _rule_discount(
                    kind, last_details.get(kind, {})
                )

    close_hour()
    if off_since is not None:
        off_periods.append({"inicio": _iso(off_since), "fim": _iso(last_moment)})
    active = [rules[k].alert for k in RULE_ORDER if rules[k].alert is not None]
    return {
        "alertas": alerts,
        "ativos": active,
        "timeline": timeline,
        "qualidade": quality,
        "lacunas": gaps,
        "paradas": off_periods,
        "ultimo": _iso(last_moment),
    }


# ---------------------------------------------------------------------------
# Carga de dados e cache
# ---------------------------------------------------------------------------
_cache = {}
_cache_lock = threading.Lock()


def _load(machine):
    with database.connection() as db:
        signature = db.execute(
            "SELECT COUNT(*) n, MIN(data) a, MAX(data) b FROM leituras WHERE maquina=?",
            (machine,),
        ).fetchone()
        if not signature["n"]:
            raise ValueError("Não há leituras salvas para esta bomba.")
        saved = database.reference_period(machine)
        key = (
            str(database.DB_PATH),
            machine,
            signature["n"],
            signature["a"],
            signature["b"],
            saved,
        )
    # Um cálculo por vez: pedidos simultâneos esperam e reaproveitam o resultado.
    with _cache_lock:
        if key in _cache:
            return _cache[key]
        with database.connection() as db:
            rows = db.execute(
                "SELECT data,valores FROM leituras WHERE maquina=? ORDER BY data",
                (machine,),
            ).fetchall()
        prepared = [
            (datetime.fromisoformat(r["data"]), json.loads(r["valores"])) for r in rows
        ]
        start, end = saved or default_period(prepared)
        try:
            ref = build_reference(prepared, start, end)
        except ValueError:
            if not saved:
                raise
            ref = build_reference(
                prepared, *default_period(prepared)
            )  # período salvo ficou sem dados
        result = simulate(prepared, ref)
        bundle = {"rows": prepared, "ref": ref, "sim": result}
        _cache.clear()
        _cache[key] = bundle
        return bundle


def _events(machine, bundle=None):
    """Eventos marcados para conferência. Os eventos de exemplo do desafio só valem
    se as leituras cobrem as datas deles; em outro mês sem aba Eventos, não há confronto."""
    stored = database.events(machine) if hasattr(database, "events") else []
    if stored:
        return stored, True
    if bundle is not None:
        first, last = _available(bundle)
        return [
            dict(e) for e in DEFAULT_EVENTS if first <= e["inicio"][:10] <= last
        ], False
    return [dict(e) for e in DEFAULT_EVENTS], False


# ---------------------------------------------------------------------------
# Projeção: quantos dias até o alarme? (reta sobre as últimas horas)
# ---------------------------------------------------------------------------
def _projection(kind, timeline, moment_iso):
    limit = ALARM_LIMITS.get(kind)
    if not limit:
        return None
    points = [
        p
        for p in timeline
        if p["operando"]
        and p["hora"] <= moment_iso
        and p["medias"].get(limit["sinal"]) is not None
    ]
    # Rotor: 5 dias de horas ligadas (a vazão também muda com a carga do dia).
    points = points[-120:] if kind == "rotor" else points[-48:]
    if len(points) < 12:
        return None
    t0 = datetime.fromisoformat(points[0]["hora"])
    xs = [
        (datetime.fromisoformat(p["hora"]) - t0).total_seconds() / 86400 for p in points
    ]
    ys = [p["medias"][limit["sinal"]] for p in points]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if not sxx:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    current = my + slope * (xs[-1] - mx)
    toward = slope > 0 if limit["direcao"] == "sobe" else slope < 0
    reached = (
        current >= limit["limite"]
        if limit["direcao"] == "sobe"
        else current <= limit["limite"]
    )
    days = None
    if reached:
        days = 0.0
    elif toward and slope:
        days = (limit["limite"] - current) / slope
    unit = limit["unidade"]
    fmt = (
        (lambda v: _fmt(v * 100, 1) + " %")
        if unit == "× normal"
        else (lambda v: _fmt(v) + " " + unit)
    )
    per_day = (
        _fmt(abs(slope) * 100, 1) + " pontos percentuais"
        if unit == "× normal"
        else _fmt(abs(slope), 2) + " " + unit
    )
    return {
        "sinal": limit["nome"],
        "valor_atual": fmt(current),
        "limite": fmt(limit["limite"]),
        "tendencia_por_dia": ("+" if slope > 0 else "−") + per_day + " por dia",
        "dias_ate_alarme": round(days, 1) if days is not None else None,
        "texto": (
            "Limite já atingido."
            if reached
            else f"Se continuar assim, atinge o limite em cerca de {_fmt(days)} dia(s)."
            if days is not None
            else "A tendência atual não aponta para o limite."
        ),
        "nota": "Estimativa por reta sobre as últimas horas; o limite é um parâmetro a confirmar com a HIGRA.",
    }


# ---------------------------------------------------------------------------
# Funções usadas pelo servidor
# ---------------------------------------------------------------------------
def _check_period(start, end):
    try:
        start = date.fromisoformat(start).isoformat()
        end = date.fromisoformat(end).isoformat()
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Informe as datas do período normal no formato AAAA-MM-DD."
        ) from exc
    if start > end:
        raise ValueError(
            "A data inicial do período normal deve ser anterior ou igual à final."
        )
    return start, end


def _available(bundle):
    rows = bundle["rows"]
    return rows[0][0].date().isoformat(), rows[-1][0].date().isoformat()


def reference_table(machine, start=None, end=None):
    """Mostra o normal de um período. Sem datas, mostra o período em uso."""
    bundle = _load(machine)
    in_use = bundle["ref"]
    if start or end:
        start, end = _check_period(start or in_use["inicio"], end or in_use["fim"])
        ref = (
            in_use
            if (start, end) == (in_use["inicio"], in_use["fim"])
            else build_reference(bundle["rows"], start, end)
        )
    else:
        ref = in_use
    first, last = _available(bundle)
    missing = ref["horas_sem_dado"]
    return {
        "maquina": machine,
        "inicio": ref["inicio"],
        "fim": ref["fim"],
        "em_uso": {"inicio": in_use["inicio"], "fim": in_use["fim"]},
        "e_o_periodo_em_uso": (ref["inicio"], ref["fim"])
        == (in_use["inicio"], in_use["fim"]),
        "dados_disponiveis": {"inicio": first, "fim": last},
        "criterio": "Rotacao (rpm) > 0",
        "leituras_consideradas": ref["leituras"],
        "horas_sem_dado": missing,
        "sinais": ref["table"],
        "explicacao_variacao": "Quanto varia no normal = 3 × desvio-padrão das leituras em torno da média "
        "do mesmo horário (a carga muda ao longo do dia).",
        "explicacao_pesos": "Vibração e mancal pesam 10 porque indicam peça quebrando; rendimento, vazão e "
        "corrente pesam médio porque também mudam com a carga; tensão pesa pouco porque "
        "vem da rede e não da bomba.",
        "aviso": (
            f"Sem leituras nas horas {', '.join(str(h) + 'h' for h in missing)}: nelas o normal usa a "
            "média geral do período."
            if missing
            else ""
        ),
        "regras_usam": "As regras usam o período de "
        + _br(in_use["inicio"])
        + " a "
        + _br(in_use["fim"])
        + " e só começam a avisar depois dele.",
    }


def set_reference(machine, start, end):
    """Salva o período em que a bomba se comportou normal e recalcula tudo."""
    start, end = _check_period(start, end)
    bundle = _load(machine)
    first, last = _available(bundle)
    if end < first or start > last:
        raise ValueError(f"Os dados desta bomba vão de {_br(first)} a {_br(last)}.")
    if end >= last:
        raise ValueError(
            "Deixe pelo menos um dia de dados depois do período normal, para as regras avaliarem."
        )
    build_reference(bundle["rows"], start, end)  # valida antes de salvar
    database.save_reference_period(machine, start, end)
    return reference_table(machine)


def reset_reference(machine):
    database.save_reference_period(machine, None, None)
    return reference_table(machine)


def _matching(events, alerts):
    comparisons, matched = [], set()
    for event in events:
        start = datetime.fromisoformat(event["inicio"])
        end = datetime.fromisoformat(event["fim"])
        alarm = datetime.fromisoformat(event["alarme"]) if event.get("alarme") else None
        lead = EVENT_LEAD.get(event["tipo"], timedelta(days=1))
        candidate = next(
            (
                a
                for a in alerts
                if a["tipo"] == event["tipo"]
                and id(a) not in matched
                and start - lead <= datetime.fromisoformat(a["confirmado_em"]) <= end
            ),
            None,
        )
        row = {
            "id": event["id"],
            "evento": event["nome"],
            "tipo": event["tipo"],
            "inicio_evento": _iso(start),
            "fim_evento": _iso(end),
            "alarme_higra": _iso(alarm),
            "regra": RULES.get(event["tipo"], {}).get("id"),
            "regra_nome": RULES.get(event["tipo"], {}).get("nome"),
            "avisou": False,
            "antes_do_alarme": False,
            "aviso_em": None,
            "aviso_id": None,
            "minutos_antes_do_alarme": None,
            "minutos_antes_do_inicio": None,
        }
        if candidate:
            matched.add(id(candidate))
            confirmed = datetime.fromisoformat(candidate["confirmado_em"])
            row.update(
                {
                    "avisou": True,
                    "aviso_em": candidate["confirmado_em"],
                    "aviso_id": candidate["id"],
                    "minutos_antes_do_inicio": int(
                        (start - confirmed).total_seconds() // 60
                    ),
                }
            )
            if alarm:
                row["minutos_antes_do_alarme"] = int(
                    (alarm - confirmed).total_seconds() // 60
                )
                row["antes_do_alarme"] = confirmed <= alarm
        comparisons.append(row)
    return comparisons, matched


def _duration(minutes):
    if minutes is None:
        return "—"
    days, rest = divmod(abs(int(minutes)), 1440)
    hours, mins = divmod(rest, 60)
    parts = [
        f"{days} d" if days else "",
        f"{hours} h" if hours else "",
        f"{mins} min" if mins or not (days or hours) else "",
    ]
    return " ".join(p for p in parts if p)


def evaluate(machine):
    """Confronto com as falhas marcadas: a regra teria avisado antes do alarme?"""
    bundle = _load(machine)
    sim = bundle["sim"]
    events, from_file = _events(machine, bundle)
    comparisons, matched = _matching(events, sim["alertas"])
    checked = bool(
        events
    )  # sem eventos marcados não dá para dizer se um aviso foi falso
    false_alerts = [
        dict(a, problema_real="não")
        for a in sim["alertas"]
        if checked and id(a) not in matched
    ]
    early = [c for c in comparisons if c["antes_do_alarme"]]
    leads = [c["minutos_antes_do_alarme"] for c in early]
    average = sum(leads) / len(leads) if leads else None
    alerts_table = []
    for alert in sim["alertas"]:
        alerts_table.append(
            {
                **alert,
                "problema_real": ("sim" if id(alert) in matched else "não")
                if checked
                else "sem eventos para conferir",
            }
        )
    return {
        "maquina": machine,
        "eventos_da_planilha": from_file,
        "referencia": {
            "inicio": bundle["ref"]["inicio"],
            "fim": bundle["ref"]["fim"],
            "filtro": "Rotacao (rpm) > 0",
            "leituras_consideradas": bundle["ref"]["leituras"],
        },
        "eventos": comparisons,
        "alertas": alerts_table,
        "falsos_positivos": false_alerts,
        "quantidade_falsos_positivos": len(false_alerts),
        "limite_falsos_positivos": FALSE_ALARM_LIMIT,
        "dentro_limite": len(false_alerts) <= FALSE_ALARM_LIMIT,
        "resumo": {
            "pegou_antes": len(early),
            "total_eventos": len(comparisons),
            "antecedencia_media_min": round(average) if average is not None else None,
            "antecedencia_media_texto": _duration(average)
            if average is not None
            else "—",
            "avisos_falsos": len(false_alerts) if checked else None,
            "total_avisos": len(sim["alertas"]),
        },
        "qualidade": sim["qualidade"],
        "lacunas": sim["lacunas"],
        "lacunas_de_comunicacao": len(sim["lacunas"]),
        "nota": "As regras rodam minuto a minuto usando só o presente e o passado. A aba Eventos e a coluna "
        "Alarme entram apenas aqui, depois, para medir a antecedência.",
    }


def _state_at(bundle, moment_iso=None):
    sim = bundle["sim"]
    points = [
        p
        for p in sim["timeline"]
        if p["operando"] and (moment_iso is None or p["hora"] <= moment_iso)
    ]
    if not points:
        return None, []
    point = points[-1]
    instant = moment_iso or sim["ultimo"]
    active = [
        a
        for a in sim["alertas"]
        if a["confirmado_em"] <= instant
        and (a["encerrado_em"] is None or a["encerrado_em"] > instant)
    ]
    return point, active


def health_score(machine, moment=None):
    """Nota atual (ou no instante pedido) com o motivo de cada desconto."""
    bundle = _load(machine)
    sim = bundle["sim"]
    point, active = _state_at(bundle, moment)
    if point is None:
        return {
            "maquina": machine,
            "nota": None,
            "snapshot_em": None,
            "status": "Sem leitura da bomba em operação.",
            "descontos": [],
            "sinais": [],
            "avisos_ativos": [],
            "formula": SCORE_FORMULA,
            "lacunas_de_comunicacao": len(sim["lacunas"]),
        }
    rows_out = []
    for alert in active:
        projection = _projection(
            alert["tipo"], sim["timeline"], moment or sim["ultimo"]
        )
        rows_out.append(
            {
                "regra": alert["nome"],
                "id_regra": alert["regra"],
                "tipo": alert["tipo"],
                "sinais": alert["sinais"],
                "pontos_descontados": alert["desconto"],
                "motivo": alert["valores"],
                "mensagem": alert["mensagem"],
                "zona": alert["zona"],
                "alerta_confirmado_em": alert["confirmado_em"],
                "inicio_condicao": alert["inicio_condicao"],
                "projecao": projection,
            }
        )
    instant = moment or sim["ultimo"]
    recent_quality = [
        q
        for q in sim["qualidade"]
        if (q.get("fim") or instant)
        >= (datetime.fromisoformat(instant) - timedelta(hours=24)).isoformat(
            timespec="minutes"
        )
        and q["inicio"] <= instant
    ]
    return {
        "maquina": machine,
        "nota": point["nota"],
        "snapshot_em": point["hora"],
        "status": "Nota da última hora com a bomba ligada"
        + (" até o instante escolhido." if moment else "."),
        "descontos": rows_out,
        "avisos_ativos": rows_out,
        "sinais": point["sinais"],
        "alarme_higra_na_hora": point["alarme_higra"],
        "formula": SCORE_FORMULA,
        "qualidade_recente": recent_quality,
        "lacunas_de_comunicacao": len(sim["lacunas"]),
        "nota_metodologica": "A nota cai quando sinais saem da faixa normal do horário e quando uma regra "
        "persistente está ativa. Bomba desligada não recebe nota; sensor travado e pico "
        "isolado são descartados e não derrubam a nota; trechos sem dados não são preenchidos.",
    }


def _daily(timeline, start=None, end=None):
    days = {}
    for point in timeline:
        day = point["hora"][:10]
        if (start and day < start) or (end and day > end):
            continue
        entry = days.setdefault(
            day,
            {
                "data": day,
                "notas": [],
                "pontos": {},
                "regras": set(),
                "alarme_higra": 0,
            },
        )
        entry["alarme_higra"] = max(entry["alarme_higra"], point["alarme_higra"])
        if point["nota"] is None:
            continue
        entry["notas"].append(point["nota"])
        for item in point["sinais"]:
            entry["pontos"][item["sinal"]] = (
                entry["pontos"].get(item["sinal"], 0) + item["desconto"]
            )
        for item in point["regras"]:
            label = f"{item['id']} {item['nome']}"
            entry["pontos"][label] = entry["pontos"].get(label, 0) + item["desconto"]
            entry["regras"].add(label)
    out = []
    for day in sorted(days):
        entry = days[day]
        if not entry["notas"]:
            continue
        top = (
            max(entry["pontos"].items(), key=lambda kv: kv[1])[0]
            if entry["pontos"]
            else None
        )
        out.append(
            {
                "data": day,
                "nota": round(sum(entry["notas"]) / len(entry["notas"]), 1),
                "minima": min(entry["notas"]),
                "regra_principal": top,
                "regras_ativas": sorted(entry["regras"]),
                "alarme_higra": entry["alarme_higra"],
                "horas_ligada": len(entry["notas"]),
            }
        )
    return out


def health_history(machine, start=None, end=None):
    try:
        start = date.fromisoformat(start).isoformat() if start else None
        end = date.fromisoformat(end).isoformat() if end else None
    except ValueError as exc:
        raise ValueError("Informe as datas no formato AAAA-MM-DD.") from exc
    if start and end and start > end:
        raise ValueError("A data inicial deve ser anterior ou igual à data final.")
    bundle = _load(machine)
    sim = bundle["sim"]
    all_days = _daily(sim["timeline"])
    if not all_days:
        raise ValueError("Não há leituras operacionais para calcular a evolução.")
    days = _daily(sim["timeline"], start, end)
    first, last = all_days[0]["data"], all_days[-1]["data"]
    period_start, period_end = start or first, end or last
    alerts = [
        {**a, "nome": a["nome"]}
        for a in sim["alertas"]
        if period_start <= a["confirmado_em"][:10] <= period_end
    ]
    scores = [d["nota"] for d in days]
    minimum = min(days, key=lambda d: d["minima"]) if days else None
    return {
        "maquina": machine,
        "inicio": period_start,
        "fim": period_end,
        "inicio_disponivel": first,
        "fim_disponivel": last,
        "nota_atual": days[-1]["nota"] if days else None,
        "data_nota_atual": days[-1]["data"] if days else None,
        "media_diaria": round(sum(scores) / len(scores), 1) if scores else None,
        "minima_diaria": minimum["minima"] if minimum else None,
        "minima_diaria_data": minimum["data"] if minimum else None,
        "dias_com_dados": len(days),
        "dias": days,
        "serie": days,
        "alertas": alerts,
        "alertas_periodo": alerts,
        "lacunas_de_comunicacao": len(sim["lacunas"]),
        "nota_metodologica": "Nota do dia = média das notas das horas em que a bomba estava ligada. "
        "Dias sem bomba ligada não recebem nota.",
    }


def simulation(machine):
    """Linha do tempo hora a hora para a tela de replay."""
    bundle = _load(machine)
    sim = bundle["sim"]
    events, from_file = _events(machine, bundle)
    comparisons, matched = _matching(events, sim["alertas"])
    timeline = [
        {
            k: p[k]
            for k in ("hora", "operando", "nota", "alarme_higra", "regras", "sinais")
        }
        for p in sim["timeline"]
    ]
    by_alert = {c["aviso_id"]: c for c in comparisons if c["aviso_id"]}
    alerts = []
    for alert in sim["alertas"]:
        event = by_alert.get(alert["id"])
        alerts.append(
            {
                **alert,
                "problema_real": "sim" if id(alert) in matched else "não",
                "evento": event["id"] if event else None,
                "evento_nome": event["evento"] if event else None,
                "alarme_higra": event["alarme_higra"] if event else None,
                "minutos_antes_do_alarme": event["minutos_antes_do_alarme"]
                if event
                else None,
                "antecedencia": _duration(event["minutos_antes_do_alarme"])
                if event
                else None,
            }
        )
    return {
        "maquina": machine,
        "inicio": sim["timeline"][0]["hora"] if sim["timeline"] else None,
        "fim": sim["ultimo"],
        "timeline": timeline,
        "alertas": alerts,
        "paradas": len(sim["paradas"]),
        "eventos": comparisons,
        "eventos_da_planilha": from_file,
        "qualidade": sim["qualidade"],
        "lacunas": sim["lacunas"],
        "regras": public_rules(),
        "formula": SCORE_FORMULA,
        "referencia": {
            "inicio": bundle["ref"]["inicio"],
            "fim": bundle["ref"]["fim"],
            "leituras": bundle["ref"]["leituras"],
            "padrao": database.reference_period(machine) is None,
        },
        "dados_disponiveis": dict(zip(("inicio", "fim"), _available(bundle))),
    }
