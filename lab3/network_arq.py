"""
Компьютерные сети. Лабораторная работа No 3.

Объединение двух предыдущих работ: надёжная передача данных протоколами
Go-Back-N и Selective Repeat поверх сети маршрутизаторов с динамической
маршрутизацией Open Shortest Path First.

В лабораторной работе No 1 протоколы ARQ работали с простым ненадёжным каналом.
Здесь они передают сегменты в сеть из лабораторной работы No 2: пакет идёт от
узла отправителя к узлу получателя через цепочку маршрутизаторов, и каждый
маршрутизатор сам решает, куда его переслать, по таблице достижимости,
вычисленной алгоритмом Дейкстры.  Каждый канал связи может потерять пакет, а
обрыв канала приводит к перестройке маршрута по таймеру соседства -- и всё это
происходит уже во время передачи данных.

Компоненты:

* ospf.Network   -- сеть маршрутизаторов с выделенным маршрутизатором (lab 2);
* arq.Simulation -- обмен по протоколу ARQ (lab 1);
* OspfMedium     -- среда передачи: упаковывает сегменты и подтверждения ARQ
                   в пакеты сети, отдаёт их маршрутизаторам и забирает, когда
                   они доходят до адресата.

Время единое для обеих частей.  Протокол ARQ живёт в виртуальных часах, сеть
шагает с периодом hop_time.  События среды попадают в ту же очередь событий,
что и события протокола, поэтому задержки на прыжках, тайм-ауты и перестройка
таблиц согласованы.  Тайм-аут отправителя вычисляется из фактической длины
маршрута, как это делается в реальных стеках: RTO должен превышать время
доставки «туда-обратно».
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "lab1"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "lab2"))

import arq                                     # noqa: E402
import ospf                                    # noqa: E402

NETWORK_STEP = "network-step"


# ---------------------------------------------------------------------------
# Среда передачи: сеть маршрутизаторов OSPF
# ---------------------------------------------------------------------------
class OspfMedium(arq.Medium):
    """
    Сеть OSPF как среда для протоколов ARQ.

    Отправитель и получатель подключены к узлам сети, поэтому между ними лежит
    несколько каналов связи.  Сегмент превращается в пакет сети и передаётся
    маршрутизаторами: каждый из них пересылает пакет следующему узлу по своей
    таблице достижимости, то есть по результату алгоритма Дейкстры.
    Подтверждения идут обратно по маршруту, который получатель видит из своей
    таблицы.

    Среда ничего не «эмулирует» сама: пакет отдаётся сети, а сеть на своих
    шагах перемещает его на один прыжок.  Среда лишь забирает из сети
    доставленные и потерянные пакеты и сообщает о них протоколу.
    """

    def __init__(self, network, source, destination, hop_time=1.0, log=False):
        """
        network     -- настроенная ospf.Network;
        source      -- узел, к которому подключён отправитель ARQ;
        destination -- узел, к которому подключён получатель ARQ;
        hop_time    -- время одного шага сети, то есть одного прыжка пакета.
        """
        self.network = network
        self.source = source
        self.destination = destination
        self.hop_time = hop_time
        self.log_events = log

        self.hops_passed = 0        # пересылок пакетов маршрутизаторами
        self.data_lost = 0          # потеряно сегментов данных
        self.ack_lost = 0           # потеряно подтверждений
        self.no_route_drops = 0     # потерь из-за отсутствия маршрута
        self.route_changes = 0      # сколько раз менялся маршрут за передачу
        self.in_flight = 0          # пакетов в сети прямо сейчас
        self.pending_restores = 0   # возвратов каналов, которые ещё впереди
        self._last_route = None

    # ------------------------------------------------------------- маршрут
    def route(self):
        """Текущий маршрут от узла отправителя к узлу получателя."""
        return self.network.routers[self.source].route_of(self.destination)

    def hops(self):
        route = self.route()
        return 0 if not route else len(route) - 1

    def observe_route(self, sim):
        """Заметить, что маршрут перестроился, и записать это в журнал."""
        route = tuple(self.route() or [])
        if self._last_route is not None and route != self._last_route:
            self.route_changes += 1
            sim.logger.log("medium", "route changed", self.source,
                           list(route), sim.now)
        self._last_route = route

    # ------------------------------------------------------------- задержки
    def one_way_delay(self):
        """
        Задержка пакета в одну сторону.

        Пакет, переданный в произвольный момент, дожидается ближайшего шага
        сети и затем проходит все прыжки, поэтому верхняя оценка равна
        (число прыжков + 1) интервалам шага сети.
        """
        return (self.hops() + 1) * self.hop_time

    def round_trip_timeout(self, window_size):
        """
        Тайм-аут, согласованный с топологией.

        Он должен превышать время доставки пакета и обратного подтверждения,
        иначе отправитель начнёт переотправлять сегменты, которые ещё идут по
        сети.  Отправитель отдаёт не больше одного пакета за шаг сети, поэтому
        самое позднее подтверждение на последний пакет окна приходит через
        window_size * hop_time + 2 * one_way_delay.  Отсюда практическое
        требование к соотношению таймеров: RTO протокола ARQ должен превышать
        время прохождения маршрута «туда и обратно».
        """
        rtt = window_size * self.hop_time + 2 * self.one_way_delay()
        return round(arq.Simulation.RTO_FACTOR * rtt, 6)

    # ------------------------------------------------------------- отправка
    def send_data(self, msg, at, sim):
        self._inject(msg, at, sim, forward=True)

    def send_ack(self, msg, at, sim):
        self._inject(msg, at, sim, forward=False)

    def _inject(self, msg, at, sim, forward):
        source = self.source if forward else self.destination
        target = self.destination if forward else self.source
        kind = "data" if forward else "ack"

        if self.network.routers[source].table.get(target, {}) \
                .get("next_hop") is None:
            # маршрута нет: пакет теряется сразу, протокол повторит по таймеру
            self._count_lost(kind, msg, sim, at, no_route=True, node=source)
            return

        # Счётчик «в полёте» увеличивается и в случае отказа: сеть уже поставила
        # пакет в список потерянных, и на ближайшем шаге среда снимет его оттуда
        # ровно один раз.
        self.in_flight += 1
        if self.network.inject(source, target, payload=(kind, msg)):
            if self.log_events:
                sim.logger.log("medium", "inject", msg.number, msg.seq, at,
                               node=source, kind=kind)
            return
        # Маршрут есть, но пакет не ушёл с первого канала.  Сеть уже занесла его
        # в список потерянных, и потеря будет учтена при разборе этого списка.
        # Считать её здесь -- значит посчитать один пакет дважды.
        if self.log_events:
            sim.logger.log("medium", "queued-drop", msg.number, msg.seq, at,
                           node=source, kind=kind)

    def _count_lost(self, kind, msg, sim, at, no_route=False, node=None):
        if kind == "data":
            self.data_lost += 1
        else:
            self.ack_lost += 1
        if no_route:
            self.no_route_drops += 1
        if self.log_events:
            sim.logger.log("medium", "drop", msg.number, msg.seq, at,
                           node=node, kind=kind)

    # ------------------------------------------------------------- события среды
    def start(self, sim):
        """Сеть живёт своим ритмом: первый шаг через hop_time после старта."""
        sim.schedule_medium(self.hop_time, (NETWORK_STEP,))

    def on_event(self, payload, sim):
        """
        Обработка событий среды в общей очереди событий протокола.

        NETWORK_STEP -- очередной шаг сети;
        break/restore -- стохастический обрыв и возврат канала связи.
        """
        kind = payload[0]

        if kind == NETWORK_STEP:
            self.step(sim)
            if sim.sender.base < sim.max_number:
                sim.schedule_medium(sim.now + self.hop_time, (NETWORK_STEP,))
            return

        if kind == "break":
            _, a, b = payload
            if self.network.break_link(a, b):
                sim.logger.log("medium", "break link", (a, b), None, sim.now)
            return

        if kind == "restore":
            _, a, b = payload
            self.pending_restores -= 1
            if self.network.restore_link(a, b):
                sim.logger.log("medium", "restore link", (a, b), None, sim.now)

    def is_stalled(self, sim):
        """
        Признак тупика: сеть успокоилась, а маршрут так и не появился.

        Так бывает, когда обрыв каналов делает назначение недостижимым.
        Тупик ищется только в устойчивом состоянии сети: сразу после обрыва или
        после возврата канала маршрутизаторы ещё перестраивают таблицы, и
        отсутствие маршрута в этот момент ничего не значит.  Если же сеть
        сошлась, в ней нет пакетов, возврата каналов не планируется и ни один
        из двух направлений не доступен, дальнейшие переотправки ничего не
        изменят, и обмен нужно остановить.  Без этого признака протокол
        крутился бы в бесконечном цикле «тайм-аут -- переотправка».
        """
        if self.pending_restores:
            return False
        if not self.network.is_converged():
            return False
        if self.route() or self.reverse_route():
            return False
        return self.in_flight <= 0

    def reverse_route(self):
        """Маршрут от узла получателя к узлу отправителя -- по его таблице."""
        return self.network.routers[self.destination].route_of(self.source)

    def step(self, sim):
        """
        Один шаг сети: маршрутизаторы пересылают пакеты на прыжок вперёд.

        После шага среда забирает из сети доставленные пакеты и передаёт их
        протоколу, а потерянные засчитывает в статистику потерь.
        """
        self.network.step()
        self.observe_route(sim)

        self.hops_passed += self.network.data_hops
        self.network.data_hops = 0

        for packet in self.network.collect_data():
            kind, msg = packet["payload"]
            self.in_flight -= 1
            if self.log_events:
                # узел, из которого пакет вышел к конечной точке ARQ
                node = packet["destination"]
                sim.logger.log("medium", "arrive", msg.number, msg.seq,
                               self.network.time, node=node, kind=kind)
            if kind == "data":
                sim.arrive_data(msg, self.network.time)
            else:
                sim.arrive_ack(msg, self.network.time)

        for packet in self.network.collect_dropped():
            kind, msg = packet["payload"]
            self.in_flight -= 1
            self._count_lost(kind, msg, sim, self.network.time)

    # ------------------------------------------------------------- статистика
    def channel_stats(self, sim):
        return {
            "data_lost": self.data_lost,
            "ack_lost": self.ack_lost,
            "loss_probability": self.network.channel_loss,
            "hops": self.hops(),
        }

    def medium_stats(self):
        return {
            "hops_passed": self.hops_passed,
            "route_changes": self.route_changes,
            "no_route_drops": self.no_route_drops,
        }


# ---------------------------------------------------------------------------
# Прогон: блок данных через сеть маршрутизаторов
# ---------------------------------------------------------------------------
def simulate(protocol="GBN", topology="linear", size=5, max_number=30,
             window_size=3, channel_loss=0.1, seed=None, hop_time=1.0,
             source=None, destination=None, log_events=False,
             break_after=None, break_link=None, restore_after=None,
             dead_multiplier=3, control_loss=0.0):
    """
    Один эксперимент: доставка блока из max_number сегментов между двумя узлами
    сети через промежуточные маршрутизаторы.

    channel_loss  -- вероятность ошибки на канале при передаче полезных
                     пакетов;
    control_loss  -- то же для служебных пакетов OSPF (HELLO, LSA).  По
                     умолчанию нулевая, чтобы изолировать поведение ARQ;
    break_after   -- через сколько секунд смоделировать обрыв канала связи;
    break_link    -- какая пара узлов теряет канал (по умолчанию -- канал в
                     середине маршрута);
    restore_after -- через сколько секунд после обрыва канал возвращается.
    """
    # шаг сети совпадает с периодом рассылки HELLO: за один шаг сети пакет
    # проходит ровно один канал связи
    network = ospf.build(topology, size, seed=seed, log_events=log_events,
                         channel_loss=channel_loss, hello_period=hop_time,
                         dead_multiplier=dead_multiplier,
                         control_loss=control_loss)
    network.run()

    if source is None:
        source = network.nodes[0]
    if destination is None:
        destination = network.nodes[-1]

    medium = OspfMedium(network, source, destination, hop_time,
                        log=log_events)

    sim = arq.Simulation(protocol, max_number=max_number,
                         window_size=window_size,
                         timeout=medium.round_trip_timeout(window_size),
                         seed=seed, log_events=log_events, medium=medium,
                         # выходная линия отправителя работает с той же
                         # скоростью, что и каналы сети: не больше одного
                         # пакета за шаг сети
                         tau=hop_time, propagation=0.0)

    if break_after is not None:
        pair = break_link or _middle_of_route(network, source, destination)
        sim.schedule_medium(break_after, ("break", pair[0], pair[1]))
        if restore_after is not None:
            medium.pending_restores += 1
            sim.schedule_medium(break_after + restore_after,
                                ("restore", pair[0], pair[1]))

    stats = sim.run()
    stats.update({
        "topology": topology,
        "size": size,
        "source": source,
        "destination": destination,
        "route": list(medium.route() or []),
        "channel_loss": channel_loss,
        "hop_time": hop_time,
        "timeout": sim.sender.timeout,
        "network_steps": network.step_number,
    })
    stats.update(medium.medium_stats())
    stats["logger"] = sim.logger
    # журнал сети нужен, чтобы показать, через какие узлы реально прошёл пакет
    stats["network_logger"] = network.logger
    return stats


def _middle_of_route(network, source, destination):
    """Канал в середине маршрута: его обрыв меняет маршрут, но не разъединяет сеть."""
    route = network.routers[source].route_of(destination)
    if not route or len(route) < 2:
        return network.links[0]
    index = len(route) // 2
    return route[index - 1], route[index]


# ---------------------------------------------------------------------------
# Серия экспериментов
# ---------------------------------------------------------------------------
def _mean(values):
    return sum(values) / len(values)


def sweep_channel_loss(topology="linear", size=5,
                       loss_arr=(0.0, 0.1, 0.2, 0.3), protocols=("GBN", "SRP"),
                       max_number=30, window_size=3, repeats=8, seed0=0):
    """Зависимость эффективности и времени от вероятности ошибки на канале."""
    rows = []
    for p in loss_arr:
        row = {"p": p}
        for protocol in protocols:
            values = [simulate(protocol, topology, size, max_number, window_size,
                               channel_loss=p, seed=seed0 + r)
                      for r in range(repeats)]
            row[f"{protocol}_k"] = _mean([v["k"] for v in values])
            row[f"{protocol}_t"] = _mean([v["time"] for v in values])
            row[f"{protocol}_hops"] = values[0]["hops"]
            row[f"{protocol}_ok"] = all(v["finished"] and v["order_ok"]
                                        for v in values)
        rows.append(row)
    return rows


def sweep_route_length(topology="linear", sizes=(3, 5, 7, 9),
                       loss_probability=0.1, protocols=("GBN", "SRP"),
                       max_number=30, window_size=3, repeats=8, seed0=0):
    """Зависимость от числа узлов, то есть от длины маршрута."""
    rows = []
    for size in sizes:
        row = {"size": size}
        for protocol in protocols:
            values = [simulate(protocol, topology, size, max_number, window_size,
                               channel_loss=loss_probability, seed=seed0 + r)
                      for r in range(repeats)]
            row[f"{protocol}_k"] = _mean([v["k"] for v in values])
            row[f"{protocol}_t"] = _mean([v["time"] for v in values])
            row[f"{protocol}_hops"] = values[0]["hops"]
            row[f"{protocol}_timeout"] = values[0]["timeout"]
            row[f"{protocol}_ok"] = all(v["finished"] and v["order_ok"]
                                        for v in values)
        rows.append(row)
    return rows


def sweep_topologies(loss_probability=0.1, size=5, max_number=30,
                     window_size=3, repeats=8, seed0=0):
    """Сравнение трёх топологий из постановки задачи."""
    rows = []
    for topology in ("linear", "ring", "star"):
        row = {"topology": topology}
        for protocol in ("GBN", "SRP"):
            values = [simulate(protocol, topology, size, max_number, window_size,
                               channel_loss=loss_probability, seed=seed0 + r)
                      for r in range(repeats)]
            row[f"{protocol}_k"] = _mean([v["k"] for v in values])
            row[f"{protocol}_t"] = _mean([v["time"] for v in values])
            row[f"{protocol}_hops"] = values[0]["hops"]
            row[f"{protocol}_ok"] = all(v["finished"] and v["order_ok"]
                                        for v in values)
        rows.append(row)
    return rows


def sweep_breaks(topology="ring", size=6, break_times=(20.0, 40.0),
                 protocols=("GBN", "SRP"), max_number=30, window_size=3,
                 repeats=8, seed0=0, loss_probability=0.05):
    """
    Передача в момент стохастического обрыва канала связи.

    Первая строка -- без обрыва, базовый уровень для сравнения.
    """
    rows = []

    baseline = {"label": "без обрыва"}
    for protocol in protocols:
        values = [simulate(protocol, topology, size, max_number, window_size,
                           channel_loss=loss_probability, seed=seed0 + r)
                  for r in range(repeats)]
        baseline[f"{protocol}_k"] = _mean([v["k"] for v in values])
        baseline[f"{protocol}_t"] = _mean([v["time"] for v in values])
        baseline[f"{protocol}_hops"] = values[0]["hops"]
        baseline[f"{protocol}_changes"] = 0
        baseline[f"{protocol}_ok"] = all(v["finished"] and v["order_ok"]
                                         for v in values)
    rows.append(baseline)

    for moment in break_times:
        row = {"label": f"обрыв при t = {moment:.0f} c"}
        for protocol in protocols:
            values = [simulate(protocol, topology, size, max_number, window_size,
                               channel_loss=loss_probability, seed=seed0 + r,
                               break_after=moment)
                      for r in range(repeats)]
            row[f"{protocol}_k"] = _mean([v["k"] for v in values])
            row[f"{protocol}_t"] = _mean([v["time"] for v in values])
            row[f"{protocol}_hops"] = values[0]["hops"]
            row[f"{protocol}_changes"] = _mean([v["route_changes"]
                                                for v in values])
            row[f"{protocol}_ok"] = all(v["finished"] and v["order_ok"]
                                        for v in values)
        rows.append(row)
    return rows


def format_table(rows, first_column):
    header = [first_column, "Go-Back-N", "", "", "Selective Repeat", "", ""]
    subheader = ["", "k", "t, с", "прыжков", "k", "t, с", "прыжков"]
    lines = []
    for row in rows:
        key = row[first_column]
        key_str = f"{key:g}" if isinstance(key, float) else str(key)
        lines.append([key_str,
                      f"{row['GBN_k']:.2f}", f"{row['GBN_t']:.1f}",
                      str(row.get("GBN_hops", "-")),
                      f"{row['SRP_k']:.2f}", f"{row['SRP_t']:.1f}",
                      str(row.get("SRP_hops", "-"))])
    width = [max(len(str(x)) for x in column)
             for column in zip(*[header, subheader] + lines)]

    def render(columns):
        return "| " + " | ".join(str(c).ljust(w)
                                 for c, w in zip(columns, width)) + " |"

    out = [render(header), render(subheader), render(["-" * w for w in width])]
    out += [render(line) for line in lines]
    return "\n".join(out)


def latex_table(rows, first_column, column_title, caption, label,
                extra_column=None):
    """Таблица результатов в формате LaTeX."""
    columns = 4 if extra_column is None else 5
    head = (
        f"{column_title} & \\multicolumn{{{columns}}}{{c|}}{{Go-Back-N}} & "
        f"\\multicolumn{{{columns}}}{{c|}}{{Selective Repeat}} \\\\\n\\hline\n"
        " & $k$ & $t$, \\text{с} & \\text{прыжков}"
        + (" & \\text{перестроек}" if extra_column else "")
        + " & $k$ & $t$, \\text{с} & \\text{прыжков}"
        + (" & \\text{перестроек}" if extra_column else "")
        + " \\\\\n\\hline\\hline\n"
    )
    body = []
    for row in rows:
        key = row[first_column]
        key_str = f"{key:g}" if isinstance(key, float) else str(key)
        line = (f"{key_str} & {row['GBN_k']:.2f} & {row['GBN_t']:.1f} & "
                f"{row.get('GBN_hops', '--')}")
        if extra_column:
            line += f" & {row.get('GBN_changes', '--'):.1f}"
        line += (f" & {row['SRP_k']:.2f} & {row['SRP_t']:.1f} & "
                 f"{row.get('SRP_hops', '--')}")
        if extra_column:
            line += f" & {row.get('SRP_changes', '--'):.1f}"
        body.append(line + " \\\\\n\\hline\n")

    spec = "|c|" + "c" * columns + "|" + "c" * columns + "|"
    return ("\\begin{table}[htbp]\n\\centering\n"
            f"\\begin{{tabular}}{{{spec}}}\n\\hline\n" + head + "".join(body) +
            f"\\end{{tabular}}\n\\caption{{{caption}}}\n\\label{{{label}}}\n"
            "\\end{table}\n")


if __name__ == "__main__":
    print("Доставка блока через сеть OSPF:")
    for topology, size in (("linear", 5), ("ring", 5), ("star", 5)):
        for protocol in ("GBN", "SRP"):
            stats = simulate(protocol, topology, size, max_number=20,
                             window_size=3, channel_loss=0.1, seed=1)
            print(f"  {topology:<7s} n={size} {protocol}: "
                  f"маршрут {stats['route']} ({stats['hops']} прыжк.), "
                  f"k={stats['k']:.2f}, t={stats['time']:.1f} c, "
                  f"RTO={stats['timeout']:.2f} c, "
                  f"потерь {stats['data_lost']}, "
                  f"доставлено {stats['delivered']}/{stats['packets']}, "
                  f"завершено {stats['finished']}")

    print()
    print("Обрыв канала связи во время передачи (кольцо n = 6, "
          "обрывается канал на маршруте):")
    for protocol in ("GBN", "SRP"):
        baseline = simulate(protocol, "ring", 6, max_number=20, window_size=3,
                            channel_loss=0.05, seed=2)
        stats = simulate(protocol, "ring", 6, max_number=20, window_size=3,
                         channel_loss=0.05, seed=2, break_after=30.0)
        print(f"  {protocol}: без обрыва k={baseline['k']:.2f} "
              f"t={baseline['time']:.1f} c; "
              f"с обрывом k={stats['k']:.2f} t={stats['time']:.1f} c, "
              f"перестроек маршрута {stats['route_changes']}, "
              f"маршрут {stats['route']}, завершено {stats['finished']}")

    print()
    print("Зависимость от вероятности ошибки на канале (линейная, n = 5):")
    print(format_table(sweep_channel_loss(max_number=20, repeats=5), "p"))
