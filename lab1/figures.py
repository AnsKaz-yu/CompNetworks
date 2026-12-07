"""
Иллюстрации к отчёту по лабораторной работе No 1.

Рисунки строятся двумя способами:

* схема скользящего окна -- по классическому определению протокола;
* диаграммы работы Go-Back-N и Selective Repeat -- по реальному журналу
  событий эмулятора (arq.simulate с log_events=True), поэтому они отражают
  фактическую работу реализованной системы.

Запуск:  python figures.py
"""

import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

import arq

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fig")


# ---------------------------------------------------------------------------
# Рис. 1. Скользящее окно
# ---------------------------------------------------------------------------
def sliding_window_figure():
    fig, ax = plt.subplots(figsize=(9, 2.6))
    ax.set_xlim(-0.6, 20.6)
    ax.set_ylim(-1.9, 1.9)
    ax.axis("off")

    n = 20
    # все четыре зоны видимы: подтверждённые, отправленные но не подтверждённые,
    # которые можно отправить, и которые отправить нельзя
    send_base, next_seq, window = 4, 8, 6

    for i in range(n):
        if i < send_base:
            color, edge = "#8FBC8F", "#2F6B2F"      # отправлено и подтверждено
        elif i < next_seq:
            color, edge = "#F5DEB3", "#B8860B"      # отправлено, не подтверждено
        elif i < send_base + window:
            color, edge = "#B0C4DE", "#3A5F8F"      # может быть отправлено
        else:
            color, edge = "#DCDCDC", "#9E9E9E"      # не может быть отправлено
        ax.add_patch(Rectangle((i + 0.08, 0.1), 0.84, 1.0,
                               facecolor=color, edgecolor=edge, linewidth=1.2))

    def marker(x, label, y=1.35):
        ax.annotate(label, xy=(x, y), xytext=(x, y + 0.55), ha="center",
                    fontsize=10, arrowprops=dict(arrowstyle="-", lw=1.0,
                                                 color="black"))

    marker(send_base + 0.5, r"$\leftarrow$ send_base")
    marker(next_seq + 0.5, r"nextseqnum $\rightarrow$")

    ax.annotate("", xy=(send_base, -0.75), xytext=(send_base + window, -0.75),
                arrowprops=dict(arrowstyle="<->", lw=1.0))
    ax.text(send_base + window / 2, -1.15, f"N = window size = {window}",
            ha="center", fontsize=10)

    labels = [(0, send_base, "already sent and ACK'ed", -0.25),
              (send_base, next_seq, "sent, not ACK'ed yet", -0.25),
              (next_seq, send_base + window, "usable, not sent yet", -0.25),
              (send_base + window, n, "not usable", -0.25)]
    for x0, x1, text, y in labels:
        if x1 > x0:
            ax.text((x0 + x1) / 2, y, text, ha="center", va="top", fontsize=8.5)

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "window.pdf"))
    plt.close(fig)


# ---------------------------------------------------------------------------
# Рис. 2, 3. Диаграммы обмена по журналу событий
# ---------------------------------------------------------------------------
RECEIVER_ACTIONS = ("deliver", "flush", "buffer", "discard", "duplicate")

# События приёмника, которые порождены приходом пакета. Внутреннее событие
# «flush» (извлечение из буфера) приходом не порождено и рисуется отдельно.
ARRIVAL_ACTIONS = {
    "GBN": ("deliver", "discard"),
    "SRP": ("deliver", "buffer", "duplicate"),
}

ARRIVAL_TEXT = {
    "deliver": "принят по порядку, ACK",
    "flush": "доставлен из буфера, ACK",
    "buffer": "буферизован (вне очереди), ACK",
    "discard": "отброшен (вне очереди), дубль ACK",
    "duplicate": "дубликат, ACK",
}

ARRIVAL_COLOR = {
    "deliver": "tab:green",
    "flush": "tab:green",
    "buffer": "tab:orange",
    "discard": "tab:red",
    "duplicate": "tab:purple",
}


def _score_run(protocol, stats):
    """Насколько диаграмма этого прогона показательна и компактна."""
    events = stats["logger"].events
    actions = {e["action"] for e in events}
    sends = sum(1 for e in events
                if e["actor"] == "sender" and e["action"] == "send")
    score = 0
    if stats["finished"]:
        score += 1
    if "timeout" in actions:
        score += 2
    if protocol == "GBN" and "discard" in actions:
        score += 2                      # приём сегмента вне очереди
    if protocol == "SRP":
        if "buffer" in actions:
            score += 2                  # сегмент принят и отложен в буфер
        if "flush" in actions:
            score += 1                  # и затем доставлен из буфера по порядку
    if "dup-ack" in actions:
        score += 1                      # досрочная переотправка по дубликату
    return score - 0.15 * max(0, sends - 12)


def _pick_run(protocol, window_size=4, max_number=8, p=0.35, attempts=800):
    """
    Найти прогон, в котором есть и потеря сегмента, и приём вне очереди,
    чтобы диаграмма была наглядной и при этом компактной.
    """
    timeout = arq.Simulation.default_timeout(window_size)
    best = None
    for seed in range(attempts):
        stats = arq.simulate(protocol, max_number=max_number,
                             window_size=window_size, loss_probability=p,
                             timeout=timeout, seed=seed, log_events=True)
        score = _score_run(protocol, stats)
        if best is None or score > best[0]:
            best = (score, stats)
        if score >= 6.0:
            break
    return best[1]


def _match_sends_with_arrivals(events, protocol, propagation=None):
    """
    Сопоставить каждую передачу пакета с реакцией приёмника на неё.

    Сопоставление выполняется по времени: приёмник регистрирует приход пакета
    ровно через время передачи и задержку распространения после его передачи.
    Сопоставление по порядку номеров было бы неверным, когда один и тот же
    сегмент передавался несколько раз или когда часть пакетов терялась.

    События «flush» (извлечение сегмента из буфера) приходом пакета не поро-
    ждены: они возвращаются отдельными строками в хронологическом порядке.
    """
    if propagation is None:
        propagation = arq.Simulation.TAU + arq.Simulation.PROPAGATION
    arrivals = [e for e in events
                if e["actor"] == "receiver"
                and e["action"] in ARRIVAL_ACTIONS[protocol]]
    used = set()

    rows = []
    for event in events:
        if event["actor"] == "sender" and event["action"] == "send":
            arrival = None
            for i, candidate in enumerate(arrivals):
                if i in used:
                    continue
                if abs(candidate["time"] - (event["time"] + propagation)) < 1e-9:
                    arrival = candidate
                    used.add(i)
                    break
            rows.append({
                "kind": "send",
                "number": event["number"],
                "seq": event["seq"],
                "time": event["time"],
                "lost": arrival is None,
                "arrival": arrival["action"] if arrival else None,
            })
        elif event["actor"] == "receiver" and event["action"] == "flush":
            rows.append({
                "kind": "flush",
                "number": event["number"],
                "seq": event["seq"],
                "time": event["time"],
                "lost": False,
                "arrival": "flush",
            })
    return rows


def sequence_diagram(protocol, filename, window_size=4, max_number=8):
    stats = _pick_run(protocol, window_size, max_number)
    rows = _match_sends_with_arrivals(stats["logger"].events, protocol)

    fig, ax = plt.subplots(figsize=(8.6, 0.5 * len(rows) + 1.6))
    ax.set_xlim(-1.6, 12.6)
    ax.set_ylim(-0.9, len(rows) + 0.8)
    ax.axis("off")

    left, right = 3.0, 9.2
    ax.text(left, len(rows) + 0.5, "sender", ha="center", fontsize=11,
            weight="bold")
    ax.text(right, len(rows) + 0.5, "receiver", ha="center", fontsize=11,
            weight="bold")
    ax.plot([left, left], [-0.4, len(rows) + 0.2], color="0.65", lw=1.0)
    ax.plot([right, right], [-0.4, len(rows) + 0.2], color="0.65", lw=1.0)

    for i, row in enumerate(rows):
        y = len(rows) - 1 - i

        if row["kind"] == "flush":
            # сегмент извлечён из буфера: пакет по каналу не приходил
            ax.plot(right, y, marker="o", color=ARRIVAL_COLOR["flush"],
                    markersize=4)
            ax.text(right + 0.3, y,
                    f"pkt {row['number']}: {ARRIVAL_TEXT['flush']}",
                    color=ARRIVAL_COLOR["flush"], fontsize=8.5, va="center")
            continue

        ax.text(left - 0.25, y, f"pkt {row['number']} (seq {row['seq']})",
                ha="right", va="center", fontsize=8.5)

        if row["lost"]:
            ax.annotate("", xy=(5.9, y), xytext=(left + 0.15, y),
                        arrowprops=dict(arrowstyle="->", color="tab:blue", lw=1.4))
            ax.text(6.15, y, r"$\times$", color="tab:red", fontsize=14,
                    ha="center", va="center", weight="bold")
            ax.text(right + 0.3, y, "потерян", color="tab:red",
                    fontsize=8.5, va="center")
            continue

        color = ARRIVAL_COLOR[row["arrival"]]
        ax.annotate("", xy=(right - 0.15, y), xytext=(left + 0.15, y),
                    arrowprops=dict(arrowstyle="->", color=color, lw=1.4))
        ax.annotate("", xy=(left + 0.15, y - 0.26), xytext=(right - 0.15, y - 0.26),
                    arrowprops=dict(arrowstyle="->", color="0.45",
                                    lw=1.0, linestyle="--"))
        ax.text(right + 0.3, y, ARRIVAL_TEXT[row["arrival"]], color=color,
                fontsize=8.5, va="center")

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)
    return stats


# ---------------------------------------------------------------------------
# Рис. 4, 5. Зависимости эффективности
# ---------------------------------------------------------------------------
def _paired(ax_left, ax_right, xs, gbn_k, gbn_t, srp_k, srp_t,
            xlabel, tick_labels=None):
    series = {
        ax_left: (gbn_k, srp_k, "коэфф. эффективности"),
        ax_right: (gbn_t, srp_t, "время передачи, с"),
    }
    for ax, (gbn_values, srp_values, title) in series.items():
        ax.plot(range(len(xs)), gbn_values, label="Go-Back-N", color="tab:blue")
        ax.plot(range(len(xs)), srp_values, label="Selective repeat",
                color="tab:orange")
        ax.set_xlabel(xlabel, fontsize=9)
        ax.set_ylabel(title, fontsize=9)
        ax.grid(True, alpha=0.4)
        ax.legend(fontsize=8)
        ax.tick_params(labelsize=8)
        if tick_labels is not None:
            ax.set_xticks(range(len(xs)))
            ax.set_xticklabels(tick_labels, fontsize=8)


def loss_probability_figure(rows, filename="p_dependence.pdf"):
    fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=(9.6, 3.4))
    xs = [r["p"] for r in rows]
    _paired(ax_left, ax_right, xs,
            [r["GBN_k"] for r in rows], [r["GBN_t"] for r in rows],
            [r["SRP_k"] for r in rows], [r["SRP_t"] for r in rows],
            "вероятность потери пакета",
            [f"{x:.1f}" for x in xs])
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)


def window_figure(rows, filename="window_dependence.pdf"):
    fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=(9.6, 3.4))
    xs = [r["window"] for r in rows]
    _paired(ax_left, ax_right, xs,
            [r["GBN_k"] for r in rows], [r["GBN_t"] for r in rows],
            [r["SRP_k"] for r in rows], [r["SRP_t"] for r in rows],
            "размер окна", [str(x) for x in xs])
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)


# ---------------------------------------------------------------------------
# Экспорт таблиц в LaTeX
# ---------------------------------------------------------------------------
def latex_table(rows, first_column, caption, label, column_title):
    head = (
        f"\\begin{{table}}[htbp]\n\\centering\n"
        f"\\begin{{tabular}}{{|c|c|c|c|c|}}\n\\hline\n"
        f" & \\multicolumn{{2}}{{c|}}{{Go-Back-N}} & "
        "\\multicolumn{2}{c|}{Selective Repeat} \\\\\n"
        "\\hline\n"
        f"{column_title} & $k$ & $t$, c & $k$ & $t$, c \\\\\n"
        "\\hline\\hline\n"
    )
    body = []
    for row in rows:
        key = row[first_column]
        key_str = f"{key:.1f}" if isinstance(key, float) else str(key)
        body.append(
            f"{key_str} & {row['GBN_k']:.2f} & {row['GBN_t']:.2f} & "
            f"{row['SRP_k']:.2f} & {row['SRP_t']:.2f} \\\\\n\\hline\n"
        )
    tail = (
        f"\\end{{tabular}}\n\\caption{{{caption}}}\n\\label{{{label}}}\n"
        "\\end{table}\n"
    )
    return head + "".join(body) + tail


def main():
    os.makedirs(OUT, exist_ok=True)
    sliding_window_figure()

    print("Диаграмма Go-Back-N ...")
    gbn = sequence_diagram("GBN", "gbn_diagram.pdf")
    print("   ", {k: gbn[k] for k in ("sent", "time", "finished")})

    print("Диаграмма Selective Repeat ...")
    srp = sequence_diagram("SRP", "srp_diagram.pdf")
    print("   ", {k: srp[k] for k in ("sent", "time", "finished")})

    print("Эксперименты: зависимость от вероятности потери ...")
    rows_p = arq.sweep_probability([i / 10 for i in range(10)], window_size=3,
                                   max_number=100, repeats=10)
    loss_probability_figure(rows_p)
    print(arq.format_table(rows_p, "p"))

    print("Эксперименты: зависимость от размера окна ...")
    rows_w = arq.sweep_window(range(2, 16), loss_probability=0.2,
                              max_number=100, repeats=10)
    window_figure(rows_w)
    print(arq.format_table(rows_w, "window", "window size"))

    with open(os.path.join(OUT, "table_p.tex"), "w", encoding="utf-8") as f:
        f.write(latex_table(rows_p, "p",
                            "Зависимость эффективности протоколов от вероятности "
                            "потери пакета при window_size = 3",
                            "tab:loss", "$p$"))
    with open(os.path.join(OUT, "table_window.tex"), "w", encoding="utf-8") as f:
        f.write(latex_table(rows_w, "window",
                            "Зависимость эффективности протоколов от размера окна",
                            "tab:window", "window size"))
    print("Готово: иллюстрации и таблицы сохранены в", OUT)


if __name__ == "__main__":
    main()
