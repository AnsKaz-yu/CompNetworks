"""
Иллюстрации к отчёту по лабораторной работе No 2.

Строятся:

* схемы топологий (линейная, кольцо, звезда) с выделенным маршрутизатором;
* диаграмма протокольного обмена (HELLO, LSA, TOPOLOGY) по журналу событий
  реальной эмуляции ospf.Network;
* график времени сходимости протокола от числа узлов;
* график восстановления таблиц достижимости после стохастических обрывов.

Запуск:  python figures.py
"""

import math
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle

import ospf

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fig")

NODE_RADIUS = 0.13


# ---------------------------------------------------------------------------
# Рис. 1. Топологии
# ---------------------------------------------------------------------------
def _draw(network, ax, title, pos, down=(), directed=None):
    """
    Схема сети.

    down     -- список пар узлов с оборванными каналами связи;
    directed -- путь полезного пакета, список узлов по порядку.
    """
    down_set = {tuple(sorted(pair)) for pair in down}

    for a, b in network.links:
        x0, y0 = pos[a]
        x1, y1 = pos[b]
        broken = tuple(sorted((a, b))) in down_set
        ax.plot([x0, x1], [y0, y1],
                color="#C0392B" if broken else "#2C3E50",
                linewidth=2.4 if broken else 1.8,
                linestyle="dashed" if broken else "solid", zorder=1)

    if directed:
        for source, target in zip(directed, directed[1:]):
            _arrow(ax, pos[source], pos[target])

    for index in network.nodes:
        x, y = pos[index]
        ax.add_patch(Circle((x, y), NODE_RADIUS, facecolor="#ECF0F1",
                            edgecolor="#2C3E50", linewidth=1.6, zorder=3))
        ax.text(x, y, str(index), ha="center", va="center", fontsize=11,
                fontweight="bold", zorder=4)

    ax.set_title(title, fontsize=11)
    ax.axis("off")
    _autoscale(ax, pos)


def _arrow(ax, start, stop):
    """Стрелка между узлами: обрезается по границе кружка, а не по точкам."""
    x0, y0 = start
    x1, y1 = stop
    length = math.hypot(x1 - x0, y1 - y0)
    if length == 0.0:
        return
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    shrink = NODE_RADIUS * 1.15
    ax.annotate("", xy=(x1 - ux * shrink, y1 - uy * shrink),
                xytext=(x0 + ux * shrink, y0 + uy * shrink),
                arrowprops=dict(arrowstyle="->", color="#27AE60", lw=2.2),
                zorder=5)


def _autoscale(ax, pos):
    xs = [xy[0] for xy in pos.values()]
    ys = [xy[1] for xy in pos.values()]
    pad = 0.4
    ax.set_xlim(min(xs) - pad, max(xs) + pad)
    ax.set_ylim(min(ys) - pad, max(ys) + pad)
    ax.set_aspect("equal", adjustable="datalim")


def _ring_positions(n):
    """Позиции узлов кольца: равномерная раскладка по окружности."""
    return {i: (math.cos(2 * math.pi * i / n + math.pi / 2),
                math.sin(2 * math.pi * i / n + math.pi / 2))
            for i in range(n)}


def _star_positions(branches):
    """Позиции узлов звезды: центр в нуле, ветки по кругу."""
    positions = {0: (0.0, 0.0)}
    for i in range(1, branches + 1):
        angle = math.pi / 2 + (i - 1) * 2 * math.pi / branches
        positions[i] = (math.cos(angle), math.sin(angle))
    return positions


def _positions(name, network):
    """Раскладка узлов схемы по типу топологии."""
    if name == "linear":
        return {index: (index, 0) for index in network.nodes}
    if name == "ring":
        return _ring_positions(len(network.nodes))
    return _star_positions(len(network.nodes) - 1)


def topologies_figure():
    fig, axes = plt.subplots(1, 3, figsize=(10.5, 3.4))

    for ax, (name, size, title) in zip(
            axes, (("linear", 5, "Линейная"),
                   ("ring", 5, "Кольцо"),
                   ("star", 5, "Звезда"))):
        network = ospf.build(name, size, log_events=False)
        _draw(network, ax, title, _positions(name, network))

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "topologies.pdf"))
    plt.close(fig)


def broken_link_figure():
    """Схема линейной сети до и после обрыва канала связи."""
    fig, axes = plt.subplots(1, 2, figsize=(10.0, 2.6))

    network = ospf.build("linear", 5, log_events=False)
    pos = _positions("linear", network)
    _draw(network, axes[0], "Исходная линейная топология", pos)
    _draw(network, axes[1], "После обрыва канала 1-2", pos, down=[(1, 2)])

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "link_break.pdf"))
    plt.close(fig)


def routing_figure(name="ring", size=6, source=0, target=3,
                   filename="routing.pdf"):
    """
    Маршрут полезного пакета: до обрыва канала и после него.

    Пакет идёт через транзитные узлы по таблицам достижимости, поэтому после
    обрыва виден пересчёт маршрута.
    """
    network = ospf.build(name, size, seed=1, log_events=False)
    network.run(max_steps=50)
    before = list(network.routers[source].route_of(target) or [])

    pos = _positions(name, network)
    # обрывается канал, лежащий на исходном маршруте
    broken = list(zip(before, before[1:]))[len(before) // 2]
    network.break_link(*broken)
    network.run(max_steps=80)
    after = list(network.routers[source].route_of(target) or [])

    fig, axes = plt.subplots(1, 2, figsize=(10.6, 3.4))
    _draw(network, axes[0],
          f"Маршрут r{source} -> r{target}: "
          f"{' -> '.join(map(str, before))}", pos, directed=before)
    _draw(network, axes[1],
          f"После обрыва {broken[0]}-{broken[1]}: "
          f"{' -> '.join(map(str, after)) if after else 'маршрута нет'}",
          pos, down=[broken], directed=after)

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)
    return before, after


# ---------------------------------------------------------------------------
# Рис. 2. Диаграмма протокольного обмена
# ---------------------------------------------------------------------------
DIAGRAM_ACTIONS = ("HELLO", "HELLO ack", "LSA", "topology built", "TOPOLOGY ->")

DIAGRAM_COLORS = {
    "HELLO": "tab:blue",
    "HELLO ack": "tab:cyan",
    "LSA": "tab:orange",
    "topology built": "0.45",
    "TOPOLOGY ->": "tab:green",
}


def protocol_diagram(name="linear", size=3, filename="ospf_exchange.pdf",
                     seed=1):
    """
    Диаграмма служебного обмена по журналу событий реальной эмуляции:
    рассылка HELLO, установление соседства, LSA-объявления, сборка и рассылка
    топологии.  Показан один цикл начальной сходимости -- до первой рассылки
    топологии всем узлам, иначе периодические HELLO заполняют рисунок.
    """
    network = ospf.build(name, size, seed=seed)
    network.run(max_steps=10)

    events = []
    for event in network.logger.events:
        if event["action"] not in DIAGRAM_ACTIONS:
            continue
        events.append(event)
        if event["action"] == "TOPOLOGY ->" and \
                _actor_of(event["data"]) == f"r{network.nodes[-1]}":
            break                  # первый цикл сходимости завершён

    actors = [f"r{index}" for index in network.nodes] + ["DR"]
    columns = {actor: position for position, actor in enumerate(actors)}

    fig, ax = plt.subplots(figsize=(2.4 + 2.3 * len(actors),
                                   0.44 * len(events) + 1.6))
    ax.set_xlim(-1.4, len(actors) - 0.6)
    ax.set_ylim(-0.8, len(events) + 1.0)
    ax.axis("off")

    for actor, x in columns.items():
        ax.text(x, len(events) + 0.7, actor, ha="center", fontsize=11,
                weight="bold")
        ax.plot([x, x], [-0.4, len(events) + 0.4], color="0.65", lw=1.0)

    for i, event in enumerate(events):
        y = len(events) - 1 - i
        kind = event["action"]
        color = DIAGRAM_COLORS[kind]
        label = _diagram_label(event)

        if kind == "topology built":
            ax.text(columns["DR"] + 0.12, y, label, ha="left", va="center",
                    fontsize=8.0, color=color)
            continue

        x_from, x_to = _diagram_endpoints(event, columns)
        ax.annotate("", xy=(x_to, y), xytext=(x_from, y),
                    arrowprops=dict(arrowstyle="->", color=color, lw=1.3))
        anchor = x_from if x_from < x_to else x_to
        side = "right" if x_from < x_to else "left"
        offset = -0.12 if side == "right" else 0.12
        ax.text(anchor + offset, y, label, ha=side, va="center",
                fontsize=8.0, color=color)

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)
    return len(events)


def _diagram_endpoints(event, columns):
    """Концы стрелки: HELLO идёт между узлами, LSA и TOPOLOGY -- через DR."""
    kind = event["action"]
    if kind == "LSA":
        return columns[_actor_of(event["source"])], columns["DR"]
    if kind == "TOPOLOGY ->":
        return columns["DR"], columns[_actor_of(event["data"])]
    return (columns[_actor_of(event["source"])],
            columns[_actor_of(event["data"])])


def _actor_of(source):
    """Узел журнала событий в подпись оси: -1 -- выделенный маршрутизатор."""
    if source == ospf.Network.DR:
        return "DR"
    return f"r{source}"


def _diagram_label(event):
    kind = event["action"]
    if kind == "HELLO":
        return f"HELLO -> {_actor_of(event['data'])}"
    if kind == "HELLO ack":
        return f"HELLO ack -> {_actor_of(event['data'])}"
    if kind == "LSA":
        return f"LSA {list(event['data'])}"
    if kind == "TOPOLOGY ->":
        return f"TOPOLOGY -> {_actor_of(event['data'])}"
    return "сбор топологии"


# ---------------------------------------------------------------------------
# Рис. 3. Сходимость протокола
# ---------------------------------------------------------------------------
def convergence_figure(filename="convergence.pdf"):
    """
    Время сходимости протокола.

    Слева -- исходная сходимость и перестройка после обрыва в зависимости от
    множителя таймера соседства dead_multiplier.  Обнаружение отказа целиком
    определяется этим таймером: чем он больше, тем позже узел потеряет соседа.

    Справа -- то же при фиксированном таймере, но для разного числа узлов.
    Исходная сходимость от диаметра сети не зависит: каждый узел сообщает свои
    LSA-объявления выделенному маршрутизатору напрямую, и объявления
    обрабатываются параллельно.  Перестройка после обрыва тоже не зависит от
    размера сети и определяется только таймером соседства.
    """
    sizes = list(range(3, 16, 2))
    multipliers = list(range(2, 9))
    labels = {"linear": "линейная", "ring": "кольцо", "star": "звезда"}
    colors = {"linear": "tab:blue", "ring": "tab:orange", "star": "tab:green"}

    by_multiplier = {name: [] for name in labels}
    by_size = {name: {"initial": [], "break": []} for name in labels}

    for dead in multipliers:
        for name in labels:
            network = ospf.build(name, 7, seed=7, log_events=False,
                                 dead_multiplier=dead)
            initial = network.run(max_steps=200)["steps"]
            a, b = network.links[len(network.links) // 2]
            network.break_link(a, b)
            steps_before = network.step_number
            network.run(max_steps=200)
            by_multiplier[name].append(network.step_number - steps_before)

    for name in labels:
        for size in sizes:
            network = ospf.build(name, size, seed=7, log_events=False,
                                 dead_multiplier=3)
            snapshot = network.run(max_steps=200)
            by_size[name]["initial"].append(snapshot["steps"])
            a, b = network.links[len(network.links) // 2]
            network.break_link(a, b)
            steps_before = network.step_number
            network.run(max_steps=200)
            by_size[name]["break"].append(network.step_number - steps_before)

    fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=(9.8, 3.4))

    for name in labels:
        ax_left.plot(multipliers, by_multiplier[name], marker="o",
                     label=labels[name], color=colors[name])
    ax_left.set_xlabel("множитель таймера соседства", fontsize=9)
    ax_left.set_ylabel("шагов до перестройки", fontsize=9)
    ax_left.set_title("зависимость от таймера соседства (n = 7)", fontsize=9.5)
    ax_left.set_xticks(multipliers)
    ax_left.grid(True, alpha=0.4)
    ax_left.legend(fontsize=8)
    ax_left.tick_params(labelsize=8)

    for name in labels:
        ax_right.plot(sizes, by_size[name]["initial"], marker="o",
                      linestyle="solid", color=colors[name],
                      label=f"{labels[name]}, исходная")
        ax_right.plot(sizes, by_size[name]["break"], marker="s",
                      linestyle="dashed", color=colors[name])
    ax_right.set_xlabel("число узлов", fontsize=9)
    ax_right.set_ylabel("шагов до сходимости", fontsize=9)
    ax_right.set_title("зависимость от размера сети (таймер = 3)", fontsize=9.5)
    ax_right.grid(True, alpha=0.4)
    ax_right.legend(fontsize=7.5)
    ax_right.tick_params(labelsize=8)

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)
    return by_multiplier, by_size


# ---------------------------------------------------------------------------
# Рис. 4. Стохастические обрывы
# ---------------------------------------------------------------------------
def stochastic_figure(name="ring", size=6, trials=60, filename="breaks.pdf",
                      seed=11):
    """
    Стохастические обрывы каналов связи: за сколько шагов протокол успевает
    перестроить таблицы достижимости после каждого изменения топологии.
    """
    import random

    rand = random.Random(seed)
    history = []
    network = ospf.build(name, size, seed=5, log_events=False)
    network.run(max_steps=50)

    while len(history) < trials:
        a, b = rand.choice(network.links)
        # половина событий -- обрыв исправного канала, половина -- возврат
        # уже оборванного: так число активных обрывов остаётся ограниченным
        if rand.random() < 0.5:
            changed = network.break_link(a, b)
        else:
            changed = network.restore_link(a, b)
        if not changed:
            continue
        steps_before = network.step_number
        network.run(max_steps=80, criterion="converged")
        history.append(network.step_number - steps_before)
        assert network.is_converged(), (
            f"обрыв {a}-{b}: таблицы не перестроились"
        )

    fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=(9.6, 3.2))

    ax_left.plot(range(1, len(history) + 1), history, marker=".",
                 color="tab:blue", lw=1.0)
    ax_left.set_xlabel("номер обрыва", fontsize=9)
    ax_left.set_ylabel("шагов до перестройки", fontsize=9)
    ax_left.grid(True, alpha=0.4)
    ax_left.tick_params(labelsize=8)

    ax_right.hist(history, bins=range(0, max(history) + 3))
    ax_right.set_xlabel("шагов до перестройки", fontsize=9)
    ax_right.set_ylabel("число случаев", fontsize=9)
    ax_right.grid(True, alpha=0.4)
    ax_right.tick_params(labelsize=8)

    fig.tight_layout()
    fig.savefig(os.path.join(OUT, filename))
    plt.close(fig)
    return history


# ---------------------------------------------------------------------------
# Экспорт таблиц в LaTeX
# ---------------------------------------------------------------------------
def latex_topology_table(network, caption, label):
    rows = []
    for index in network.nodes:
        router = network.routers[index]
        cells = []
        for destination in network.nodes:
            if destination == index:
                cells.append("--")
            else:
                entry = router.table[destination]
                if entry["distance"] is None:
                    cells.append("$\\infty$")
                else:
                    cells.append(str(entry["distance"]))
        rows.append(f"{index} & " + " & ".join(cells) + " \\\\\n\\hline\n")
    header = " & ".join(["узел"] + [str(i) for i in network.nodes])
    return (
        "\\begin{table}[htbp]\n\\centering\n"
        f"\\begin{{tabular}}{{|c|{'c' * len(network.nodes)}|}}\n\\hline\n"
        f"{header} \\\\\n\\hline\\hline\n"
        + "".join(rows).rstrip("\\hline\n") + "\\hline\n"
        f"\\end{{tabular}}\n\\caption{{{caption}}}\n\\label{{{label}}}\n"
        "\\end{table}\n"
    )


def main():
    os.makedirs(OUT, exist_ok=True)

    print("Топологии ...")
    topologies_figure()
    broken_link_figure()

    print("Диаграмма протокольного обмена ...")
    count = protocol_diagram("linear", 3)
    print(f"   событий на диаграмме: {count}")

    print("Сходимость ...")
    convergence_figure()

    print("Стохастические обрывы ...")
    history = stochastic_figure("ring", 6, trials=50)
    print(f"   среднее число шагов перестройки: {sum(history) / len(history):.2f}")

    print("Маршрут полезного пакета ...")
    before, after = routing_figure("ring", 6)
    print(f"   {before} -> {after}")

    print("Таблицы ...")
    for name, size, label in (("linear", 4, "table_linear"),
                              ("ring", 5, "table_ring"),
                              ("star", 4, "table_star")):
        network = ospf.build(name, size, seed=1, log_events=False)
        network.run(max_steps=50)
        with open(os.path.join(OUT, f"{label}.tex"), "w", encoding="utf-8") as f:
            f.write(latex_topology_table(
                network,
                f"Таблицы достижимости, топология {name} (n = {size})",
                f"tab:{label}"))
    print("Готово:", OUT)


if __name__ == "__main__":
    main()
