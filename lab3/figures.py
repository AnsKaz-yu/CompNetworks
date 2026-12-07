"""
Иллюстрации к отчёту по лабораторной работе No 3.

Строятся:

* схема передачи блока данных через сеть: маршрут, транзитные узлы, обратный
  путь подтверждений;
* диаграмма событий объединения протоколов по журналу реальной эмуляции;
* графики серий экспериментов: зависимость от вероятности ошибки на канале,
  от длины маршрута, сравнение топологий и поведение при обрыве канала связи;
* таблицы в формате LaTeX по фактическим замерам.

Запуск:  python figures.py
"""

import math
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "lab1"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "lab2"))

import arq                   # noqa: E402
import network_arq as na     # noqa: E402
import ospf                  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fig")

NODE_RADIUS = 0.13


def _linear_positions(n):
    return {i: (i, 0) for i in range(n)}


def _ring_positions(n):
    return {i: (math.cos(2 * math.pi * i / n + math.pi / 2),
                math.sin(2 * math.pi * i / n + math.pi / 2))
            for i in range(n)}


def _star_positions(n):
    """Узел 0 -- центр, остальные равномерно по кругу."""
    positions = {0: (0.0, 0.0)}
    branches = n - 1
    for i in range(1, n):
        angle = math.pi / 2 + (i - 1) * 2 * math.pi / branches
        positions[i] = (math.cos(angle), math.sin(angle))
    return positions


POSITIONS = {"linear": _linear_positions, "ring": _ring_positions,
             "star": _star_positions}


# ---------------------------------------------------------------------------
# Рис. 1. Схема передачи через сеть
# ---------------------------------------------------------------------------
def _draw_network(ax, network, pos, title, route=(), ack_route=(), down=(),
                  source=None, destination=None):
    """
    Схема сети со стрелками полезного обмена.

    source, destination -- узлы, к которым подключены отправитель и получатель
    ARQ: в звезде это не первый и не последний узел списка.
    """
    down_set = {tuple(sorted(pair)) for pair in down}

    for a, b in network.links:
        x0, y0 = pos[a]
        x1, y1 = pos[b]
        broken = tuple(sorted((a, b))) in down_set
        ax.plot([x0, x1], [y0, y1],
                color="#C0392B" if broken else "#2C3E50",
                linewidth=2.4 if broken else 1.7,
                linestyle="dashed" if broken else "solid", zorder=1)

    # маршрут сегментов и обратный путь подтверждений рисуем со смещением,
    # чтобы они не наложились друг на друга
    for hop_from, hop_to in zip(route, route[1:]):
        _arrow(ax, pos[hop_from], pos[hop_to], "#27AE60", 0.0, 2.2)
    for hop_from, hop_to in zip(ack_route, ack_route[1:]):
        _arrow(ax, pos[hop_from], pos[hop_to], "#8E44AD", -0.09, 1.8,
               linestyle=(0, (4, 2)))

    for index in network.nodes:
        x, y = pos[index]
        ax.add_patch(Circle((x, y), NODE_RADIUS, facecolor="#ECF0F1",
                            edgecolor="#2C3E50", linewidth=1.6, zorder=3))
        ax.text(x, y, str(index), ha="center", va="center", fontsize=11,
                fontweight="bold", zorder=4)

    if source is None:
        source = network.nodes[0]
    if destination is None:
        destination = network.nodes[-1]
    ax.text(pos[source][0], pos[source][1] - 0.3, "отправитель",
            ha="center", fontsize=8.5)
    ax.text(pos[destination][0], pos[destination][1] - 0.3, "получатель",
            ha="center", fontsize=8.5)

    ax.set_title(title, fontsize=10)
    ax.axis("off")
    xs = [xy[0] for xy in pos.values()]
    ys = [xy[1] for xy in pos.values()]
    ax.set_xlim(min(xs) - 0.4, max(xs) + 0.4)
    ax.set_ylim(min(ys) - 0.55, max(ys) + 0.4)
    # узлы должны оставаться кругами, а не превращаться в эллипсы
    ax.set_aspect("equal", adjustable="datalim")


def _arrow(ax, start, stop, color, offset, width, linestyle="solid"):
    x0, y0 = start
    x1, y1 = stop
    length = math.hypot(x1 - x0, y1 - y0)
    if length == 0.0:
        return
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    # смещение перпендикулярно направлению стрелки
    nx, ny = -uy, ux
    x0 += nx * offset
    y0 += ny * offset
    x1 += nx * offset
    y1 += ny * offset
    shrink = NODE_RADIUS * 1.1
    ax.annotate("", xy=(x1 - ux * shrink, y1 - uy * shrink),
                xytext=(x0 + ux * shrink, y0 + uy * shrink),
                arrowprops=dict(arrowstyle="->", color=color, lw=width,
                                linestyle=linestyle),
                zorder=5)


def scheme_figure(topology="linear", size=5, filename="scheme.pdf"):
    """Схема: сегменты идут по маршруту, подтверждения -- в обратную сторону."""
    stats = na.simulate("GBN", topology, size, max_number=12, window_size=3,
                        channel_loss=0.0, seed=1)
    network = ospf.build(topology, size, seed=1, log_events=False,
                         hello_period=1.0)
    network.run()

    route = stats["route"]
    ack_route = list(reversed(route))
    pos = POSITIONS[topology](size)

    fig, ax = plt.subplots(figsize=(7.2, 3.0 if topology == "linear" else 4.2))
    _draw_network(ax, network, pos,
                  f"Передача блока через сеть: топология {topology}, "
                  f"n = {size}",
                  route=route, ack_route=ack_route,
                  source=stats["source"], destination=stats["destination"])
    ax.text(0.5, -0.02,
            f"маршрут {' -> '.join(map(str, route))} "
            f"({stats['hops']} прыжк.), RTO = {stats['timeout']:.1f} c",
            transform=ax.transAxes, ha="center", fontsize=9)
    handles = [plt.Line2D([], [], color="#27AE60", lw=2.2,
                          label="сегменты данных"),
               plt.Line2D([], [], color="#8E44AD", lw=1.8, linestyle="--",
                          label="подтверждения")]
    ax.legend(handles=handles, fontsize=8.5, loc="upper right", frameon=False)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)
    return stats


# ---------------------------------------------------------------------------
# Рис. 2. Лента событий объединения протоколов
# ---------------------------------------------------------------------------
SENDER_LABELS = {
    "send": lambda e: f"передача сегмента {e['number']}",
    "ack": lambda e: f"получено ACK (seq {e['seq']})",
    "timeout": lambda e: f"тайм-аут сегмента {e['number']}",
    "go-back-n": lambda e: "переотправка всего окна",
}

RECEIVER_LABELS = {
    "deliver": lambda e: f"принят сегмент {e['number']}",
    "discard": lambda e: f"отброшен сегмент {e['number']}",
    "buffer": lambda e: f"сегмент {e['number']} в буфер",
    "flush": lambda e: f"из буфера: сегмент {e['number']}",
    "duplicate": lambda e: f"дубликат сегмента {e['number']}",
}

MEDIUM_COLORS = {
    "send": "tab:blue", "ack": "tab:green", "timeout": "tab:red",
    "go-back-n": "tab:red", "deliver": "tab:green", "discard": "tab:red",
    "buffer": "tab:orange", "flush": "tab:green", "duplicate": "tab:purple",
    "inject": "0.4", "arrive": "0.3", "drop": "tab:red",
    "route changed": "tab:orange", "break link": "tab:orange",
    "data fwd": "0.35", "data in": "tab:green", "data drop": "tab:red",
}


def timeline_figure(topology="linear", size=5, seed=3, protocol="GBN",
                    loss_probability=0.25, max_number=6,
                    filename="timeline.pdf"):
    """
    Лента событий связки «ARQ поверх OSPF»: отправитель, маршрутизаторы сети,
    получатель.

    Рисунок строится по журналам обеих подсистем одного реального прогона,
    поэтому видно, как потеря пакета на одном из каналов приводит к тайм-ауту и
    переотправке, а пересылка подтверждений идёт через те же узлы в обратную
    сторону.
    """
    stats = na.simulate(protocol, topology, size, max_number=max_number,
                        window_size=3, channel_loss=loss_probability,
                        seed=seed, log_events=True)
    rows = _timeline_rows(stats, size)
    rows = _trim(rows, 34)

    fig, ax = plt.subplots(figsize=(2.4 + 2.0 * (size + 2),
                                   0.42 * len(rows) + 1.8))
    columns = {name: index for index, name in enumerate(
        ["sender"] + [f"r{i}" for i in range(size)] + ["receiver"])}
    ax.set_xlim(-1.5, len(columns) - 0.9)
    ax.set_ylim(-0.9, len(rows) + 1.0)
    ax.axis("off")

    for name, x in columns.items():
        ax.text(x, len(rows) + 0.7, name, ha="center", fontsize=10,
                weight="bold")
        ax.plot([x, x], [-0.4, len(rows) + 0.4], color="0.65", lw=1.0)

    for i, row in enumerate(rows):
        y = len(rows) - 1 - i
        color = MEDIUM_COLORS.get(row["kind"], "k")
        x_from, x_to = columns[row["from"]], columns[row["to"]]
        if x_from == x_to:
            ax.text(x_from + 0.14, y, row["label"], ha="left", va="center",
                    fontsize=7.8, color=color)
            continue
        ax.annotate("", xy=(x_to, y), xytext=(x_from, y),
                    arrowprops=dict(arrowstyle="->", color=color, lw=1.2))
        if x_from < x_to:
            ax.text(x_from - 0.14, y, row["label"], ha="right", va="center",
                    fontsize=7.8, color=color)
        else:
            ax.text(x_to + 0.14, y, row["label"], ha="left", va="center",
                    fontsize=7.8, color=color)

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)
    return stats, len(rows)


def _timeline_rows(stats, size):
    """
    Собрать строки ленты из журналов протокола ARQ и сети OSPF.

    Сеть регистрирует пересылку пакета в виде пары (назначение, следующий узел)
    и не различает типы полезной нагрузки, поэтому направление пакета
    восстанавливается по адресату: пакеты с адресом узла получателя -- сегменты
    данных, с адресом узла отправителя -- подтверждения.
    """
    source = stats["source"]
    destination = stats["destination"]
    events = list(stats["logger"].events) + list(stats["network_logger"].events)
    events.sort(key=lambda e: e["time"])

    rows = []
    for event in events:
        actor, kind = event["actor"], event["action"]

        if kind in SENDER_LABELS and actor == "sender":
            rows.append({"from": "sender", "to": "sender", "kind": kind,
                         "label": SENDER_LABELS[kind](event),
                         "time": event["time"]})
        elif kind in RECEIVER_LABELS and actor == "receiver":
            rows.append({"from": "receiver", "to": "receiver", "kind": kind,
                         "label": RECEIVER_LABELS[kind](event),
                         "time": event["time"]})
        elif actor == "medium" and kind == "inject":
            # узел, в который пакет попал из среды, и тип пакета известны
            # из журнала: сегменты идут к получателю, подтверждения -- обратно
            node = event.get("node", source)
            is_ack = event.get("kind") == "ack"
            label = "ACK в сеть" if is_ack else f"в сеть: {event['number']}"
            rows.append({"from": "sender" if not is_ack else "receiver",
                         "to": f"r{node}", "kind": kind, "label": label,
                         "time": event["time"]})
        elif actor == "medium" and kind == "arrive":
            # для сегмента данных конечная точка -- узел получателя и строка
            # receiver; приход подтверждения показывать не нужно, его видит
            # отправитель в своём событии ack
            node = event.get("node", destination)
            if event.get("kind") != "ack":
                rows.append({"from": f"r{node}", "to": "receiver",
                             "kind": kind,
                             "label": f"дошёл: {event['number']}",
                             "time": event["time"]})
        elif actor == "medium" and kind == "drop":
            node = event.get("node")
            lane = f"r{node}" if node is not None else f"r{source}"
            rows.append({"from": lane, "to": lane, "kind": kind,
                         "label": f"потерян: {event['number']}",
                         "time": event["time"]})
        elif actor == "medium" and kind == "route changed":
            rows.append({"from": f"r{source}", "to": f"r{source}", "kind": kind,
                         "label": f"маршрут {event['data']}",
                         "time": event["time"]})
        elif actor == "medium" and kind == "break link":
            rows.append({"from": f"r{event['data'][0]}",
                         "to": f"r{event['data'][1]}", "kind": kind,
                         "label": "обрыв канала", "time": event["time"]})
        elif kind in ("data fwd", "data in", "data drop"):
            node = int(actor[1:])
            rows.append(_network_row(kind, node, event, size, destination))

    return [row for row in rows if row is not None]


def _network_row(kind, node, event, size, destination):
    data = event["data"]
    if kind == "data fwd":
        target, next_hop = data
        lane_from, lane_to = f"r{node}", f"r{next_hop}"
        label = "ACK" if target != destination else "сегмент"
        return {"from": lane_from, "to": lane_to, "kind": kind,
                "label": label, "time": event["time"]}
    if kind == "data in":
        return {"from": f"r{node}", "to": f"r{node}", "kind": kind,
                "label": "вручен получателю", "time": event["time"]}
    return {"from": f"r{node}", "to": f"r{node}", "kind": kind,
            "label": "потерян в узле", "time": event["time"]}


def _trim(rows, limit):
    """Оставить первые limit строк: весь обмен на рисунок не помещается."""
    return rows[:limit]


# ---------------------------------------------------------------------------
# Рис. 3-6. Графики серий экспериментов
# ---------------------------------------------------------------------------
def _two_panel(rows, first_column, filename, caption_values=None):
    xs = [row[first_column] for row in rows]
    positions = list(range(len(xs)))

    fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=(9.8, 3.3))
    for ax, key, ylabel in ((ax_left, "k", "коэфф. эффективности"),
                            (ax_right, "t", "время передачи, с")):
        ax.plot(positions, [row[f"GBN_{key}"] for row in rows], marker="o",
                label="Go-Back-N", color="tab:blue")
        ax.plot(positions, [row[f"SRP_{key}"] for row in rows], marker="s",
                label="Selective repeat", color="tab:orange")
        ax.set_ylabel(ylabel, fontsize=9)
        ax.set_xticks(positions)
        ax.set_xticklabels([_format_key(x) for x in xs], fontsize=8)
        ax.grid(True, alpha=0.4)
        ax.legend(fontsize=8)
        ax.tick_params(labelsize=8)

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)


def _format_key(x):
    if isinstance(x, float):
        # шаг сетки может быть мельче одного знака
        return f"{x:g}"
    if isinstance(x, str) and len(x) > 12:
        return x.replace(" при t =", "\nпри t =")
    return str(x)


def channel_loss_figure(loss_arr=(0.0, 0.05, 0.1, 0.15, 0.2),
                        topology="linear", size=5, repeats=8,
                        filename="channel_loss.pdf"):
    rows = na.sweep_channel_loss(topology=topology, size=size,
                                 loss_arr=loss_arr, max_number=30,
                                 repeats=repeats)
    _two_panel(rows, "p", filename)
    return rows


def route_length_figure(sizes=(3, 4, 5, 6, 7, 8), loss_probability=0.1,
                        repeats=8, filename="route_length.pdf"):
    rows = na.sweep_route_length(sizes=sizes, loss_probability=loss_probability,
                                 max_number=30, repeats=repeats)
    _two_panel(rows, "size", filename)
    return rows


def topologies_figure(loss_probability=0.1, size=5, repeats=8,
                      filename="topologies.pdf"):
    rows = na.sweep_topologies(loss_probability=loss_probability, size=size,
                               max_number=30, repeats=repeats)
    _two_panel(rows, "topology", filename)
    return rows


def breaks_figure(topology="ring", size=6, break_times=(20.0, 40.0, 60.0),
                  repeats=8, filename="breaks.pdf"):
    rows = na.sweep_breaks(topology=topology, size=size,
                           break_times=break_times, max_number=30,
                           repeats=repeats)
    _two_panel(rows, "label", filename)
    return rows


def timeout_figure(sizes=(3, 4, 5, 6, 7, 8, 9), filename="timeout.pdf"):
    """
    Согласование таймеров: RTO протокола ARQ против задержки сети и времени
    перестройки маршрута после обрыва.
    """
    hops, rto, path_delay, rebuild = [], [], [], []
    for size in sizes:
        stats = na.simulate("GBN", "linear", size, max_number=10,
                            window_size=3, channel_loss=0.0, seed=1)
        route = stats["route"]
        hops.append(len(route) - 1)
        rto.append(stats["timeout"])
        # задержка пакета «туда и обратно» без очереди на выходной линии
        path_delay.append(2 * (len(route) - 1 + 1) * stats["hop_time"])
        # время перестройки маршрута: таймер соседства + обмен LSA
        network = ospf.build("linear", size, seed=1, log_events=False,
                             hello_period=stats["hop_time"])
        network.run()
        a, b = network.links[len(network.links) // 2]
        network.break_link(a, b)
        steps_before = network.step_number
        network.run(max_steps=80)
        rebuild.append((network.step_number - steps_before) * stats["hop_time"])

    fig, ax = plt.subplots(figsize=(6.8, 3.3))
    positions = list(range(len(sizes)))
    ax.plot(positions, rto, marker="o", label="RTO протокола ARQ",
            color="tab:red")
    ax.plot(positions, path_delay, marker="s", label="задержка «туда-обратно»",
            color="tab:blue")
    ax.plot(positions, rebuild, marker="^", label="перестройка маршрута",
            color="tab:orange")
    ax.set_xticks(positions)
    ax.set_xticklabels([str(s) for s in sizes], fontsize=8)
    ax.set_xlabel("число узлов на маршруте", fontsize=9)
    ax.set_ylabel("время, с", fontsize=9)
    ax.grid(True, alpha=0.4)
    ax.legend(fontsize=8)
    ax.tick_params(labelsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)
    return {"sizes": sizes, "rto": rto, "path_delay": path_delay,
            "rebuild": rebuild, "hops": hops}


# ---------------------------------------------------------------------------
# Рис. 7. Сравнение с одиночным каналом (лабораторная работа No 1)
# ---------------------------------------------------------------------------
def comparison_figure(loss_arr=(0.0, 0.1, 0.2), topology="linear", size=5,
                      repeats=8, filename="comparison.pdf"):
    """
    Одна и та же реализация протокола: одиночный канал (lab 1) и сеть из
    нескольких каналов (lab 3).  Потери на пути складываются, поэтому
    эффективность в сети ниже при равной вероятности ошибки на канале.
    """
    fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=(9.8, 3.3))
    positions = list(range(len(loss_arr)))

    for protocol, color in (("GBN", "tab:blue"), ("SRP", "tab:orange")):
        channel_k, network_k = [], []
        for p in loss_arr:
            values = [arq.simulate(protocol, max_number=30, window_size=3,
                                   loss_probability=p, seed=r)["k"]
                      for r in range(repeats)]
            channel_k.append(sum(values) / len(values))
            values = [na.simulate(protocol, topology, size, max_number=30,
                                  window_size=3, channel_loss=p, seed=r)["k"]
                      for r in range(repeats)]
            network_k.append(sum(values) / len(values))

        ax_left.plot(positions, channel_k, marker="o", color=color,
                     label=f"{protocol}, канал")
        ax_right.plot(positions, network_k, marker="s", color=color,
                      label=f"{protocol}, сеть")

    for ax, title in ((ax_left, "одиночный канал (lab 1)"),
                      (ax_right, f"сеть из {size} узлов (lab 3)")):
        ax.set_title(title, fontsize=9.5)
        ax.set_xlabel("вероятность ошибки на канале", fontsize=9)
        ax.set_ylabel("коэфф. эффективности", fontsize=9)
        ax.set_xticks(positions)
        ax.set_xticklabels([f"{p:.1f}" for p in loss_arr], fontsize=8)
        ax.grid(True, alpha=0.4)
        ax.legend(fontsize=8)
        ax.tick_params(labelsize=8)

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)


# ---------------------------------------------------------------------------
# Экспорт таблиц
# ---------------------------------------------------------------------------
def main():
    os.makedirs(OUT, exist_ok=True)

    print("Схема передачи ...")
    scheme_figure("linear", 5)

    print("Лента событий ...")
    _, count = timeline_figure("linear", 5)
    print(f"   событий на ленте: {count}")

    print("Зависимость от вероятности ошибки на канале ...")
    rows_loss = channel_loss_figure()
    print(na.format_table(rows_loss, "p"))

    print("Зависимость от длины маршрута ...")
    rows_route = route_length_figure()
    print(na.format_table(rows_route, "size"))

    print("Сравнение топологий ...")
    rows_topo = topologies_figure()
    print(na.format_table(rows_topo, "topology"))

    print("Обрывы канала связи ...")
    rows_breaks = breaks_figure()
    print(na.format_table(rows_breaks, "label"))

    print("Согласование таймеров ...")
    timeout_figure()

    print("Сравнение с одиночным каналом ...")
    comparison_figure()

    print("Таблицы LaTeX ...")
    with open(os.path.join(OUT, "table_loss.tex"), "w", encoding="utf-8") as f:
        f.write(na.latex_table(rows_loss, "p", "$p$",
                               "Зависимость эффективности и времени передачи "
                               "от вероятности ошибки на канале (линейная "
                               "топология, n = 5)", "tab:loss"))
    with open(os.path.join(OUT, "table_route.tex"), "w", encoding="utf-8") as f:
        f.write(na.latex_table(rows_route, "size", "$n$",
                               "Зависимость от числа узлов на маршруте "
                               "(линейная топология, p = 0.1)", "tab:route"))
    with open(os.path.join(OUT, "table_topologies.tex"), "w",
              encoding="utf-8") as f:
        f.write(na.latex_table(rows_topo, "topology", "топология",
                               "Сравнение топологий при p = 0.1",
                               "tab:topologies"))
    with open(os.path.join(OUT, "table_breaks.tex"), "w", encoding="utf-8") as f:
        f.write(na.latex_table(rows_breaks, "label", "условие",
                               "Передача при стохастическом обрыве канала связи "
                               "(кольцо, n = 6)", "tab:breaks",
                               extra_column="changes"))
    print("Готово:", OUT)


if __name__ == "__main__":
    main()
