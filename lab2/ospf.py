"""
Компьютерные сети. Лабораторная работа No 2.

Реализация протокола динамической маршрутизации Open Shortest Path First.

Система состоит из множества взаимодействующих маршрутизаторов и одного
выделенного маршрутизатора (designated router, DR).  Каждый маршрутизатор
знает только своих непосредственных соседей: на этапе установления соседства
он рассылает по всем своим каналам связи HELLO-пакеты и ждёт подтверждений.
Соседство считается установленным после двустороннего обмена HELLO.  Затем
маршрутизатор отправляет DR объявление LSA (link-state advertisement) со
списком соседей; DR строит полную топологию сегмента и рассылает её всем
участникам, после чего каждый маршрутизатор независимо вычисляет кратчайшие
пути алгоритмом Дейкстры.

Каналы связи могут случайно обрываться.  Обрыв моделируется только на уровне
канала: маршрутизаторы узнают о нём по таймеру соседства -- от соседа
перестают приходить HELLO-пакеты.  Соседство разрывается, изменённое состояние
каналов сообщается выделенному маршрутизатору, и таблицы достижимости
перестраиваются.

Время дискретно и разбито на интервалы рассылки HELLO (hello period).  Шаг
модели состоит из фаз, в которых узлы сначала только отправляют сообщения, а
затем все сообщения доставляются адресатам, поэтому результат не зависит от
порядка обхода узлов.
"""

import enum
import random
from collections import deque


class MsgType(enum.Enum):
    HELLO = enum.auto()        # установление соседства
    LSA = enum.auto()          # объявление о состоянии каналов связи
    TOPOLOGY = enum.auto()     # полная топология от выделенного маршрутизатора
    ROUTE = enum.auto()        # пакет данных, передаваемый по маршруту


class State(enum.Enum):
    INIT = enum.auto()         # таблица достижимости неактуальна
    SYNCED = enum.auto()       # таблица достижимости получена


class Message:
    """Служебное сообщение протокола либо полезная нагрузка."""

    __slots__ = ("type", "sender", "data", "version")

    def __init__(self, msg_type, sender, data=None, version=None):
        self.type = msg_type
        self.sender = sender
        self.data = data
        self.version = version      # версия топологии для TOPOLOGY-сообщений

    def __str__(self):
        return f"{self.type.name}(from r{self.sender}, {self.data})"


class Logger:
    """Журнал событий протокола."""

    def __init__(self, enabled=False):
        self.enabled = enabled
        self.events = []

    def log(self, actor, action, source, data, at):
        if self.enabled:
            self.events.append({"actor": actor, "action": action,
                                "source": source, "data": data, "time": at})

    def find(self, action=None, actor=None):
        return [e for e in self.events
                if (action is None or e["action"] == action)
                and (actor is None or e["actor"] == actor)]

    def summary(self, limit=40):
        lines = []
        for event in self.events[:limit]:
            lines.append(f"  t={event['time']:>5.1f} {event['actor']:<4s} "
                         f"{event['action']:<15s} {event['source']} "
                         f"{event['data']}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Канал связи
# ---------------------------------------------------------------------------
class Channel:
    """
    Дуплексный канал связи между двумя узлами.

    Канал хранит сообщения в двух очередях и умеет имитировать обрыв: пока
    канал оборван, сообщения не проходят ни в одном направлении.

    Вероятность ошибки задаётся отдельно для полезной передачи и для служебного
    обмена протокола.  В моделях маршрутизации служебные пакеты (HELLO, LSA)
    обычно считаются надёжными: иначе потеря HELLO рвёт соседство, и вместо
    поведения протокола ARQ мы измеряем неустойчивость самой маршрутизации.
    При желании оба параметра можно сделать равными и увидеть, как потеря
    служебных пакетов сказывается на доставке данных.
    """

    def __init__(self, index, a, b, loss_probability=0.0,
                 control_loss_probability=0.0, generator=None):
        self.index = index
        self.endpoints = (a, b)
        self.queues = {a: deque(), b: deque()}       # служебные сообщения
        self.data_queues = {a: deque(), b: deque()}  # полезные пакеты
        self.up = True
        self.loss_probability = loss_probability
        self.control_loss_probability = control_loss_probability
        self.rand = generator or random.Random()
        self.lost = 0
        self.control_lost = 0

    def neighbor_of(self, node):
        if node not in self.endpoints:
            raise ValueError(f"node {node} is not attached to channel {self.index}")
        return self.endpoints[1] if node == self.endpoints[0] else self.endpoints[0]

    def send(self, from_node, msg):
        """Положить сообщение в очередь адресата. False -- канал недоступен."""
        if not self.up:
            return False

        is_data = msg.type is MsgType.ROUTE
        probability = self.loss_probability if is_data \
            else self.control_loss_probability
        if self.rand.random() < probability:
            if is_data:
                self.lost += 1
            else:
                self.control_lost += 1
            return False

        queues = self.data_queues if is_data else self.queues
        queues[self.neighbor_of(from_node)].append(msg)
        return True

    def deliver(self, node):
        """Забрать все накопившиеся для узла служебные сообщения."""
        if not self.up:
            return []
        messages = list(self.queues[node])
        self.queues[node].clear()
        return messages

    def deliver_data(self, node):
        """Забрать все накопившиеся для узла полезные пакеты."""
        if not self.up:
            return []
        messages = list(self.data_queues[node])
        self.data_queues[node].clear()
        return messages

    def break_link(self):
        """
        Оборвать канал.

        Очередь полезных пакетов возвращается наружу: стоявшие в ней пакеты
        считаются потерянными, и вызывающая сторона заносит их в список
        потерянных, иначе они исчезли бы молча.
        """
        self.up = False
        stuck = []
        for queues in (self.queues, self.data_queues):
            for queue in queues.values():
                if queues is self.data_queues:
                    stuck.extend(queue)
                queue.clear()
        return stuck

    def restore(self):
        self.up = True


# ---------------------------------------------------------------------------
# Топология и алгоритм Дейкстры
# ---------------------------------------------------------------------------
class Topology:
    """Неориентированный граф сети: список смежности с единичными весами."""

    def __init__(self, nodes=()):
        self.links = {index: set() for index in nodes}

    def add_node(self, index):
        self.links.setdefault(index, set())

    def add_link(self, i, j):
        self.add_node(i)
        self.add_node(j)
        self.links[i].add(j)
        self.links[j].add(i)

    def remove_link(self, i, j):
        self.links.get(i, set()).discard(j)
        self.links.get(j, set()).discard(i)

    def neighbors(self, index):
        return sorted(self.links.get(index, set()))

    def nodes(self):
        return sorted(self.links)

    def copy(self):
        clone = Topology()
        clone.links = {i: set(neighbors) for i, neighbors in self.links.items()}
        return clone

    def is_same(self, other):
        return self.links == other.links

    def shortest_paths(self, start):
        """
        Алгоритм Дейкстры: номер узла -> (расстояние, путь от start).

        Недостижимые узлы получают расстояние None: маршрута к ним нет.
        """
        distance = {node: None for node in self.links}
        previous = {node: None for node in self.links}
        distance[start] = 0
        unvisited = set(self.links)

        while unvisited:
            reachable = [node for node in unvisited if distance[node] is not None]
            if not reachable:
                break
            current = min(reachable, key=lambda node: distance[node])
            unvisited.discard(current)
            for neighbor in self.neighbors(current):
                if neighbor not in unvisited:
                    continue
                candidate = distance[current] + 1
                if distance[neighbor] is None or candidate < distance[neighbor]:
                    distance[neighbor] = candidate
                    previous[neighbor] = current

        result = {}
        for node in self.links:
            if distance[node] is None:
                result[node] = (None, [])
                continue
            path = []
            step = node
            while step is not None:
                path.append(step)
                step = previous[step]
            result[node] = (distance[node], list(reversed(path)))
        return result

    def routing_table(self, start):
        """
        Таблица достижимости маршрутизатора start.

        Для каждого назначения хранятся расстояние, полный путь и next hop --
        сосед, которому пакет передаётся на входе в сеть.
        """
        table = {}
        for node, (distance, path) in self.shortest_paths(start).items():
            if node == start:
                continue
            table[node] = {
                "distance": distance,
                "path": path,
                "next_hop": path[1] if distance is not None else None,
            }
        return table

    def __str__(self):
        return "\n".join(f"{i}: {self.neighbors(i)}" for i in self.nodes())


# ---------------------------------------------------------------------------
# Маршрутизатор
# ---------------------------------------------------------------------------
class Router:
    """
    Маршрутизатор сегмента множественного доступа.

    У него есть каналы связи с соседними маршрутизаторами и отдельный канал с
    выделенным маршрутизатором.  Маршрутизатор не знает топологию сети, пока
    не получит её от DR, и таблицы достижимости вычисляет сам.
    """

    def __init__(self, index, channels, dr_channel, logger,
                 hello_period=1.0, dead_multiplier=3):
        self.index = index
        self.channels = channels              # каналы с соседями
        self.dr_channel = dr_channel          # канал с выделенным маршрутизатором
        self.logger = logger
        self.hello_period = hello_period
        # соседство считается потерянным, если HELLO от соседа не приходили
        # дольше dead_multiplier интервалов рассылки
        self.dead_after = dead_multiplier * hello_period

        self.seen = {}               # index соседа -> число полученных HELLO
        self.last_heard = {}         # index соседа -> момент последнего HELLO
        self.adjacency = set()       # установленное соседство
        self.topology = None
        self.table = {}
        self.state = State.INIT
        self.applied_version = -1    # версия топологии, применённая узлом
        self.lsa_dirty = True        # есть ли новые сведения для DR
        self.delivered = []          # принятые полезные пакеты

    # ------------------------------------------------------ служебный обмен
    def send_hello(self, at):
        """HELLO рассылается периодически по всем исправным каналам связи."""
        for channel in self.channels:
            neighbor = channel.neighbor_of(self.index)
            if channel.send(self.index, Message(MsgType.HELLO, self.index)):
                self.logger.log(f"r{self.index}", "HELLO", self.index, neighbor, at)

    def send_lsa(self, at):
        """Объявление о состоянии каналов уходит выделенному маршрутизатору."""
        msg = Message(MsgType.LSA, self.index, sorted(self.adjacency))
        if self.dr_channel.send(self.index, msg):
            self.lsa_dirty = False
            self.logger.log(f"r{self.index}", "LSA", self.index,
                            sorted(self.adjacency), at)

    def on_hello(self, msg, at):
        neighbor = msg.sender
        self.seen[neighbor] = self.seen.get(neighbor, 0) + 1
        self.last_heard[neighbor] = at

        channel = self.channel_to(neighbor)
        if channel is not None and channel.up and neighbor not in self.adjacency:
            # подтверждаем соседство ответным HELLO
            channel.send(self.index, Message(MsgType.HELLO, self.index))
            self.logger.log(f"r{self.index}", "HELLO ack", self.index, neighbor, at)

        if neighbor in self.adjacency:
            return
        if self.seen[neighbor] >= 2:
            # двусторонний обмен HELLO: соседство установлено
            self.adjacency.add(neighbor)
            self.lsa_dirty = True
            self.state = State.INIT
            self.logger.log(f"r{self.index}", "adjacency up", self.index,
                            sorted(self.adjacency), at)

    def check_dead_neighbors(self, at):
        """Сосед, от которого давно нет HELLO, исключается из смежности."""
        lost = []
        for neighbor in sorted(self.adjacency):
            last = self.last_heard.get(neighbor, -float("inf"))
            if at - last >= self.dead_after:
                lost.append(neighbor)
        for neighbor in lost:
            self.adjacency.discard(neighbor)
            self.seen.pop(neighbor, None)
            self.last_heard.pop(neighbor, None)
            self.lsa_dirty = True
            self.state = State.INIT
            self.logger.log(f"r{self.index}", "adjacency down", self.index,
                            neighbor, at)
        return lost

    def on_topology(self, msg, at):
        self.topology = msg.data.copy()
        self.table = self.topology.routing_table(self.index)
        self.state = State.SYNCED
        self.logger.log(f"r{self.index}", "SPF", self.index,
                        {destination: entry["path"]
                         for destination, entry in sorted(self.table.items())}, at)

    def channel_to(self, neighbor):
        for channel in self.channels:
            if neighbor in channel.endpoints:
                return channel
        return None

    # ------------------------------------------------------ пересылка данных
    def route_of(self, destination):
        entry = self.table.get(destination)
        return None if entry is None else entry["path"]

    def next_hop_for(self, destination):
        entry = self.table.get(destination)
        return None if entry is None else entry["next_hop"]

    def forward(self, msg, at, network):
        """
        Переслать пакет данных по таблице достижимости.

        Если назначение -- этот узел, пакет принимается.  Если маршрут неизвестен
        или следующий узел недоступен, пакет теряется и попадает в список
        потерянных: по нему среда передачи судит о числе потерь.
        """
        destination = msg.data["destination"]
        if destination == self.index:
            self.delivered.append(msg.data)
            self.logger.log(f"r{self.index}", "data in", self.index,
                            msg.data, at)
            return True

        next_hop = self.next_hop_for(destination)
        if next_hop is None:
            self.logger.log(f"r{self.index}", "data drop", self.index,
                            msg.data, at)
            network.dropped.append(msg.data)
            return False
        channel = self.channel_to(next_hop)
        if channel is None or not channel.send(self.index, msg):
            self.logger.log(f"r{self.index}", "data drop", self.index,
                            msg.data, at)
            network.dropped.append(msg.data)
            return False
        network.data_hops += 1
        self.logger.log(f"r{self.index}", "data fwd", self.index,
                        (msg.data["destination"], next_hop), at)
        return True

    def __repr__(self):
        return f"Router({self.index}, {self.state.name})"


# ---------------------------------------------------------------------------
# Выделенный маршрутизатор
# ---------------------------------------------------------------------------
class DesignatedRouter:
    """
    Выделенный маршрутизатор сегмента.

    Собирает LSA-объявления от всех маршрутизаторов, строит по ним полную
    топологию и, как только сведения собраны со всех узлов, рассылает её
    участникам сегмента.
    """

    def __init__(self, channels, logger, nodes):
        self.channels = channels              # каналы со всеми маршрутизаторами
        self.logger = logger
        self.nodes = list(nodes)
        self.topology = Topology(self.nodes)
        self.received = {}                    # index узла -> список соседей
        self.version = 0
        self.broadcast_version = -1

    def on_lsa(self, msg, at):
        neighbors = sorted(msg.data)
        if self.received.get(msg.sender) == neighbors:
            return                       # объявление не изменилось
        self.received[msg.sender] = neighbors
        self.logger.log("DR", "LSA", msg.sender, neighbors, at)
        self._rebuild(at)

    def _rebuild(self, at):
        """
        Сборка топологии по объявлениям.

        Ребро включается в граф, только если его подтвердили оба конца, то есть
        соседство установлено с обеих сторон.
        """
        topology = Topology(self.nodes)
        for index, neighbors in self.received.items():
            for neighbor in neighbors:
                if neighbor in self.received and index in self.received[neighbor]:
                    topology.add_link(index, neighbor)
        if topology.is_same(self.topology):
            return
        self.topology = topology
        self.version += 1
        self.logger.log("DR", "topology built", -1,
                        {i: topology.neighbors(i) for i in topology.nodes()}, at)

    def complete(self):
        """Сведения о соседях собраны со всех маршрутизаторов сегмента."""
        return set(self.received) >= set(self.nodes)

    def broadcast(self, at):
        """Рассылка топологии всем маршрутизаторам сегмента."""
        for channel in self.channels:
            if not channel.up:
                continue
            router_index = channel.neighbor_of(Network.DR)
            channel.send(Network.DR, Message(MsgType.TOPOLOGY, Network.DR,
                                             self.topology.copy(), self.version))
            self.logger.log("DR", "TOPOLOGY ->", -1, router_index, at)
        self.broadcast_version = self.version


# ---------------------------------------------------------------------------
# Сеть
# ---------------------------------------------------------------------------
class Network:
    """
    Сеть маршрутизаторов с выделенным маршрутизатором.

    nodes -- список номеров узлов;
    links -- список пар индексов, соединённых каналами связи.
    """

    DR = -1

    def __init__(self, nodes, links, seed=None, hello_period=1.0,
                 log_events=True, channel_loss=0.0, dead_multiplier=3,
                 control_loss=0.0):
        """
        channel_loss -- вероятность ошибки на канале при передаче пакетов
                        полезной нагрузки;
        control_loss -- вероятность ошибки при передаче служебных пакетов
                        протокола (HELLO, LSA, TOPOLOGY).  По умолчанию нулевая:
                        иначе потеря HELLO рвёт соседство, и измерять нужно
                        неустойчивость маршрутизации, а не поведение ARQ.
        """
        self.nodes = list(nodes)
        self.links = [tuple(sorted(link)) for link in links]
        self.rand = random.Random(seed)
        self.logger = Logger(enabled=log_events)
        self.hello_period = hello_period
        self.channel_loss = channel_loss
        self.control_loss = control_loss
        self.time = 0.0
        self.step_number = 0
        self.dropped = []          # потерянные полезные пакеты
        self.data_hops = 0         # пересылок полезных пакетов с прошлого шага

        # каналы между маршрутизаторами
        self.channels = []
        attached = {index: [] for index in self.nodes}
        for a, b in self.links:
            channel = Channel(len(self.channels), a, b, channel_loss,
                              control_loss, self.rand)
            self.channels.append(channel)
            attached[a].append(channel)
            attached[b].append(channel)

        # каналы с выделенным маршрутизатором: служебный обмен внутри сегмента
        # считается надёжным
        self.dr_channels = []
        dr_channel_of = {}
        for index in self.nodes:
            channel = Channel(len(self.channels) + len(self.dr_channels),
                              self.DR, index, 0.0, 0.0, self.rand)
            self.dr_channels.append(channel)
            dr_channel_of[index] = channel

        self.routers = {
            index: Router(index, attached[index], dr_channel_of[index],
                          self.logger, hello_period, dead_multiplier)
            for index in self.nodes
        }
        self.dr = DesignatedRouter(self.dr_channels, self.logger, self.nodes)

    # ------------------------------------------------------------- граф
    def channel_between(self, a, b):
        for channel in self.channels:
            if set(channel.endpoints) == {a, b}:
                return channel
        return None

    def physical_neighbors(self, index):
        return {b if a == index else a for a, b in self.links if index in (a, b)}

    def up_neighbors(self, index):
        return {channel.neighbor_of(index) for channel in self.channels
                if index in channel.endpoints and channel.up}

    def adjacency_of(self, index):
        return sorted(self.routers[index].adjacency)

    # ------------------------------------------------------------- протокол
    def step(self):
        """
        Один интервал рассылки HELLO, разбитый на фазы:

        1. контроль живости соседства и периодическая рассылка HELLO;
        2. доставка HELLO -- узлы подтверждают соседство;
        3. узлы сообщают DR сведения об установленных соседствах (LSA);
        4. DR собирает топологию и рассылает её (TOPOLOGY);
        5. узлы получают топологию и запускают алгоритм Дейкстры.
        """
        at = self.time

        for router in self.routers.values():
            router.check_dead_neighbors(at)
            router.send_hello(at)

        for router in self.routers.values():
            for channel in router.channels:
                for msg in channel.deliver(router.index):
                    if msg.type is MsgType.HELLO:
                        router.on_hello(msg, at)

        for router in self.routers.values():
            if router.lsa_dirty:
                router.send_lsa(at)

        for channel in self.dr_channels:
            for msg in channel.deliver(self.DR):
                if msg.type is MsgType.LSA:
                    self.dr.on_lsa(msg, at)

        if self.dr.complete() and self.dr.version != self.dr.broadcast_version:
            self.dr.broadcast(at)

        for router in self.routers.values():
            for msg in router.dr_channel.deliver(router.index):
                if msg.type is MsgType.TOPOLOGY and \
                        msg.version is not None and \
                        msg.version > router.applied_version:
                    router.applied_version = msg.version
                    router.on_topology(msg, at)

        # 6. пересылка полезных пакетов на один прыжок
        self.forward_data(at)

        self.time += self.hello_period
        self.step_number += 1
        return self

    def forward_data(self, at):
        """
        Каждый маршрутизатор обрабатывает пакеты данных, дошедшие до него.

        Очередь каналов копируется до начала обработки, иначе пакет, принятый
        транзитным узлом на этом же шаге, ушёл бы дальше и прошёл несколько
        прыжков за один шаг сети.
        """
        pending = []
        for router in self.routers.values():
            for channel in router.channels:
                messages = channel.deliver_data(router.index)
                pending.extend((router, msg) for msg in messages)
        for router, msg in pending:
            router.forward(msg, at, self)

    def is_stable(self):
        """
        Сеть устойчива, когда выполнено три условия:

        1. каждый узел видит всех соседей, с которыми его соединён исправный
           канал связи (двустороннее соседство установлено везде);
        2. выделенный маршрутизатор собрал LSA-объявления от всех узлов и
           разослал актуальную топологию;
        3. каждый узел применил эту топологию и вычислил таблицы достижимости.
        """
        for router in self.routers.values():
            if router.adjacency != self.up_neighbors(router.index):
                return False
            if router.lsa_dirty or router.state is not State.SYNCED:
                return False
            if router.applied_version < self.dr.version:
                return False
        return self.dr.complete()

    def is_converged(self):
        """
        Полная сходимость, проверяемая наблюдателем.

        Отличается от is_stable тем, что дополнительно требует, чтобы
        восстановленная выделенным маршрутизатором топология совпадала с
        фактическими исправными каналами связи.  Это нужно после обрыва:
        пока узлы не обнаружили потерю соседа по таймеру, сеть выглядит
        устойчивой, но уже с устаревшей топологией.
        """
        if not self.is_stable():
            return False
        actual = {index: set() for index in self.nodes}
        for channel in self.channels:
            if channel.up:
                a, b = channel.endpoints
                actual[a].add(b)
                actual[b].add(a)
        known = {index: set(self.dr.topology.neighbors(index))
                 for index in self.nodes}
        return actual == known

    def run(self, max_steps=100, criterion="converged"):
        """
        Прогон протокола до сходимости.

        criterion="converged" (по умолчанию) -- строгая проверка: топология,
        восстановленная выделенным маршрутизатором, совпадает с фактическими
        исправными каналами.  criterion="stable" -- более слабый признак
        устойчивости, который может сработать и на устаревших данных.
        """
        check = self.is_stable if criterion == "stable" else self.is_converged
        for _ in range(max_steps):
            self.step()
            if check():
                break
        return self.snapshot()

    # ------------------------------------------------------------- изменения сети
    def break_link(self, a, b):
        """
        Стохастический обрыв канала связи.

        О самом обрыве знают только концы канала: маршрутизаторы обнаруживают
        его по таймеру соседства и перестраивают таблицы достижимости.
        """
        channel = self.channel_between(a, b)
        if channel is None or not channel.up:
            return False
        # пакеты, которые шли по этому каналу, считаются потерянными
        for msg in channel.break_link():
            self.dropped.append(msg.data)
        self.logger.log("network", "link down", (a, b), None, self.time)
        return True

    def restore_link(self, a, b):
        channel = self.channel_between(a, b)
        if channel is None or channel.up:
            return False
        channel.restore()
        self.logger.log("network", "link up", (a, b), None, self.time)
        return True

    # ------------------------------------------------------------- данные
    def inject(self, source, destination, payload=None):
        """
        Передать пакет данных от source к destination по найденным маршрутам.

        Пакет ставится в очередь передачи исходного узла и продвигается по сети
        на последующих шагах, как и остальные сообщения.
        """
        packet = {"from": source, "destination": destination,
                  "payload": payload, "injected_at": self.time}
        router = self.routers[source]
        next_hop = router.next_hop_for(destination)
        if next_hop is None:
            self.logger.log(f"r{source}", "data drop", source, packet, self.time)
            self.dropped.append(packet)
            return False
        channel = router.channel_to(next_hop)
        if channel is None or not channel.send(source, Message(MsgType.ROUTE,
                                                                source, packet)):
            self.logger.log(f"r{source}", "data drop", source, packet, self.time)
            self.dropped.append(packet)
            return False
        self.data_hops += 1
        self.logger.log(f"r{source}", "data fwd", source,
                        (destination, next_hop), self.time)
        return True

    def collect_data(self):
        """Полезные пакеты, доставленные адресатам."""
        arrived = []
        for router in self.routers.values():
            arrived.extend(router.delivered)
            router.delivered.clear()
        return arrived

    def collect_dropped(self):
        """
        Полезные пакеты, потерянные в сети.

        Пакет теряется, если маршрутизатор не знает маршрута до назначения либо
        следующий канал связи недоступен или отбросил пакет.
        """
        dropped, self.dropped = self.dropped, []
        return dropped

    # ------------------------------------------------------------- наблюдения
    def snapshot(self):
        return {
            "topology": {i: self.dr.topology.neighbors(i) for i in self.nodes},
            "adjacency": {i: self.adjacency_of(i) for i in self.nodes},
            "tables": {i: {destination: entry["path"]
                           for destination, entry in
                           sorted(self.routers[i].table.items())}
                       for i in self.nodes},
            "distances": {i: {destination: entry["distance"]
                              for destination, entry in
                              sorted(self.routers[i].table.items())}
                          for i in self.nodes},
            "stable": self.is_stable(),
            "converged": self.is_converged(),
            "time": self.time,
            "steps": self.step_number,
        }

    def tables_str(self):
        lines = []
        for index in self.nodes:
            router = self.routers[index]
            lines.append(f"r{index}:")
            for destination, entry in sorted(router.table.items()):
                way = " -> ".join(str(n) for n in entry["path"])
                lines.append(f"    {destination}: d={entry['distance']} "
                             f"next={entry['next_hop']} path=[{way}]")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Топологии из постановки задачи
# ---------------------------------------------------------------------------
def linear_topology(n=4):
    """Линейная топология: узлы соединены последовательно."""
    return list(range(n)), [(i, i + 1) for i in range(n - 1)]


def ring_topology(n=5):
    """Топология «кольцо»: каждый узел связан с двумя соседями."""
    return list(range(n)), [(i, (i + 1) % n) for i in range(n)]


def star_topology(n=5):
    """Топология «звезда»: центральный узел 0 соединён с остальными n-1 узлами."""
    return list(range(n)), [(0, i) for i in range(1, n)]


TOPOLOGIES = {
    "linear": linear_topology,
    "ring": ring_topology,
    "star": star_topology,
}


def build(name, size=None, seed=None, log_events=True, hello_period=1.0,
          channel_loss=0.0, dead_multiplier=3, control_loss=0.0):
    factory = TOPOLOGIES[name]
    nodes, links = factory(size) if size is not None else factory()
    return Network(nodes, links, seed=seed, hello_period=hello_period,
                   log_events=log_events, channel_loss=channel_loss,
                   dead_multiplier=dead_multiplier,
                   control_loss=control_loss)


if __name__ == "__main__":
    for name, size in (("linear", 4), ("ring", 5), ("star", 4)):
        network = build(name, size, seed=1)
        snapshot = network.run()
        print(f"\n=== {name} (n = {size}) ===")
        print("topology:")
        print(network.dr.topology)
        print("adjacency:", snapshot["adjacency"])
        print(f"steps: {snapshot['steps']}, stable: {snapshot['stable']}")
        print(network.tables_str())

        a, b = network.links[0]
        print(f"\n-- обрыв канала {a}-{b} --")
        network.break_link(a, b)
        snapshot = network.run(max_steps=60)
        print("topology:")
        print(network.dr.topology)
        print(f"steps: {snapshot['steps']}, stable: {snapshot['stable']}")
        print(network.tables_str())
