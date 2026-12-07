"""
Компьютерные сети. Лабораторная работа No 1.

Реализация протоколов автоматического запроса повторной передачи
Go-Back-N и Selective Repeat.

Система состоит из трёх элементов:

* Sender      -- отправитель, формирует сегменты данных и передаёт их;
* Receiver    -- получатель, принимает сегменты и сообщает о факте доставки;
* MsgQueue    -- канал коммуникации, который хранит сообщения между отправкой
                 и получением, а также имитирует их потерю.

Модель времени -- дискретно-событийная.  Время идёт виртуальными часами,
каждое событие (передача пакета, приход пакета, срабатывание таймера) имеет
свой момент.  Канал связи последовательный: в каждый момент времени по нему
передаётся только один пакет, поэтому отправка ставится в очередь передачи,
а таймер взводится от фактического момента ухода пакета в канал.  Такая модель
делает эксперимент воспроизводимым и не зависящим от планировщика ОС.
"""

import enum
import heapq
import random
from collections import deque


class MessageStatus(enum.Enum):
    OK = enum.auto()
    LOST = enum.auto()


class MsgType(enum.Enum):
    DATA = enum.auto()
    ACK = enum.auto()


class Message:
    """Сегмент данных либо подтверждение, передаваемые по каналу."""

    __slots__ = ("type", "seq", "number", "status")

    def __init__(self, msg_type, seq, number, status=MessageStatus.OK):
        self.type = msg_type
        self.seq = seq              # порядковый номер, используемый протоколом
        self.number = number        # уникальный номер сегмента в блоке
        self.status = status

    def copy(self):
        return Message(self.type, self.seq, self.number, self.status)

    def __str__(self):
        return f"{self.type.name}({self.number}:{self.seq},{self.status.name})"


class MsgQueue:
    """Канал связи, имитирующий потерю пакетов с вероятностью loss_probability."""

    def __init__(self, loss_probability=0.3, generator=None):
        self.loss_probability = loss_probability
        self.rand = generator or random.Random()
        self.lost = 0
        self.passed = 0

    def transmit(self, msg):
        """Попытка передать сообщение; None -- если пакет потерян."""
        if self.rand.random() < self.loss_probability:
            self.lost += 1
            msg.status = MessageStatus.LOST
            return None
        self.passed += 1
        return msg.copy()


class Logger:
    """Журнал событий обмена, по нему строится диаграмма работы протокола."""

    def __init__(self, enabled=False):
        self.enabled = enabled
        self.events = []

    def log(self, actor, action, number, seq, at, **extra):
        """
        Записать событие.

        extra -- необязательные сведения среды передачи (узел, тип пакета):
        они нужны, чтобы по журналу можно было восстановить, через какой
        маршрутизатор прошёл пакет.
        """
        if self.enabled:
            event = {"actor": actor, "action": action, "number": number,
                     "seq": seq, "time": at}
            event.update(extra)
            self.events.append(event)


def resolve(seq, left, modulus):
    """
    Восстановление номера сегмента по его порядковому номеру.

    Пространство нумерации конечно (modulus = 2 * window_size), поэтому одному
    порядковому номеру соответствуют два кандидата.  Окном разрешения служит
    полуинтервал [left, left + modulus): он покрывает все номера, которые в
    данный момент могут иметь смысл, и содержит каждого кандидата не более чем
    по одному разу.
    """
    return left + (seq - left) % modulus


# ---------------------------------------------------------------------------
# Отправитель
# ---------------------------------------------------------------------------
class Sender:
    """
    Отправитель выбранного протокола.

    Go-Back-N: один таймер на весь набор неподтверждённых сегментов; при его
    истечении переотправляются все сегменты окна, начиная с самого старого
    неподтверждённого.
    Selective Repeat: таймер на каждый сегмент; переотправляется только тот
    сегмент, на который не пришёл ответ.

    Состояние сегментов:

    * queued    -- сегмент поставлен в очередь передачи, но ещё не уходил;
    * inflight  -- сегмент передан и ждёт подтверждения.
    """

    def __init__(self, protocol, window_size=3, modulus=6, timeout=0.2,
                 fast_retransmit=False, logger=None):
        if protocol not in ("GBN", "SRP"):
            raise ValueError(f"unknown protocol: {protocol}")
        self.protocol = protocol
        self.window = window_size
        self.modulus = modulus
        self.timeout = timeout
        # быстрая повторная передача по дубликату подтверждения: по умолчанию
        # выключена -- протоколы работают только по таймеру
        self.fast_retransmit = fast_retransmit
        self.logger = logger or Logger()

        self.base = 0                 # самый старый неподтверждённый сегмент
        self.next_to_send = 0         # первый сегмент, ещё не бравшийся в окно
        self.sent = 0                 # сколько раз сегменты уходили в канал
        self.queue = deque()          # очередь передачи
        self.state = {}               # номер сегмента -> queued / inflight
        self.inflight_at = {}         # номер сегмента -> момент его передачи
        self.timers = {}              # номер сегмента -> дедлайн (SRP)
        self.timer_deadline = None    # общий дедлайн таймера (GBN)
        self.dup_acks = 0             # число дубликатов подтверждения подряд

    # -------------------------------------------------------------- helpers
    def seq_of(self, number):
        return number % self.modulus

    def window_end(self, max_number):
        return min(self.base + self.window, max_number)

    def _packet(self, number):
        return Message(MsgType.DATA, self.seq_of(number), number)

    def _enqueue(self, number, front=False):
        """Поставить сегмент в очередь передачи, не допуская дублей."""
        if self.state.get(number) == "queued":
            return
        self.state[number] = "queued"
        if front:
            self.queue.appendleft(number)
        else:
            self.queue.append(number)

    def _arm_gbn_timer(self, at, sim):
        """В Go-Back-N таймер единственный, он привязан к сегменту base."""
        if self.protocol != "GBN" or self.timer_deadline is not None:
            return
        if self.base not in self.inflight_at:
            return
        self.timer_deadline = self.inflight_at[self.base] + self.timeout
        sim.arm_timer(None, self.timer_deadline)

    # -------------------------------------------------------------- actions
    def transmit(self, at, max_number, sim):
        """
        Передать один пакет из очереди передачи.  Если канал занят -- отложить
        событие; если очередь пуста -- ничего не делать (обмен продвигают
        подтверждения и таймеры).
        """
        if at < sim.busy_until:
            sim.schedule_send(at)
            return

        while self.next_to_send < self.window_end(max_number):
            self._enqueue(self.next_to_send)
            self.next_to_send += 1

        while self.queue:
            number = self.queue.popleft()
            if self.state.get(number) != "queued":
                continue
            if number < self.base:
                # сегмент подтверждён кумулятивным ответом, он больше не нужен
                del self.state[number]
                continue
            break
        else:
            self._arm_gbn_timer(at, sim)
            return

        self.state[number] = "inflight"
        self.inflight_at[number] = at
        self.sent += 1
        self.logger.log("sender", "send", number, self.seq_of(number), at)

        if self.protocol == "GBN":
            self._arm_gbn_timer(at, sim)
        else:
            self.timers[number] = at + self.timeout
            sim.arm_timer(number, at + self.timeout)

        sim.put_data_on_wire(self._packet(number), at)
        if self.queue:
            sim.schedule_send(at + sim.tau)

    def on_ack(self, msg, at, max_number, sim):
        number = resolve(msg.seq, self.base - self.window, self.modulus)

        if self.protocol == "GBN":
            if number < self.base:
                # Дубликат подтверждения: приёмник получил сегмент вне очереди,
                # значит самый старый неподтверждённый сегмент потерян.  При
                # включённой быстрой повторной передаче окно переотправляется
                # досрочно, не дожидаясь истечения таймера.
                self.logger.log("sender", "dup-ack", number, msg.seq, at)
                self.dup_acks += 1
                if self.fast_retransmit and self.base < self.next_to_send:
                    self.dup_acks = 0
                    self.go_back_n(at, sim)
                return
            if number >= self.base + self.window:
                self.logger.log("sender", "stale-ack", number, msg.seq, at)
                return
            # кумулятивное подтверждение: всё вплоть до number доставлено
            for n in range(self.base, number + 1):
                self._forget(n)
            self.base = number + 1
            self.dup_acks = 0
            # окно сдвинулось: переотправка оставшихся сегментов считается
            # заново от момента их передачи
            self.timer_deadline = None
            self._arm_gbn_timer(at, sim)
        else:
            if self.state.get(number) != "inflight":
                self.logger.log("sender", "stale-ack", number, msg.seq, at)
                return
            self._forget(number)
            # окно сдвигается только по сегментам, идущим по порядку
            while self.base < self.next_to_send \
                    and self.state.get(self.base) is None:
                self.base += 1

        self.logger.log("sender", "ack", number, msg.seq, at)
        sim.schedule_send(at)

    def go_back_n(self, at, sim):
        """Переотправка всего окна, начиная с самого старого неподтверждённого."""
        self.logger.log("sender", "go-back-n", self.base,
                        self.seq_of(self.base), at)
        self.timer_deadline = None
        for number in range(self.base, self.next_to_send):
            self.state.pop(number, None)
            self.inflight_at.pop(number, None)
            self.timers.pop(number, None)
        self.queue.clear()
        for number in range(self.base, self.next_to_send):
            self._enqueue(number)
        sim.schedule_send(at)

    def on_timeout(self, number, at, sim):
        if self.protocol == "GBN":
            if self.timer_deadline is None or at < self.timer_deadline:
                return                      # устаревшее событие таймера
            self.timer_deadline = None
            if self.base >= self.next_to_send:
                return
            self.logger.log("sender", "timeout", self.base,
                            self.seq_of(self.base), at)
            self.go_back_n(at, sim)
            return

        deadline = self.timers.get(number)
        if deadline is None or at < deadline:
            return
        del self.timers[number]
        if self.state.get(number) != "inflight":
            return
        self.logger.log("sender", "timeout", number, self.seq_of(number), at)
        self.state.pop(number, None)
        self.inflight_at.pop(number, None)
        self._enqueue(number, front=True)
        sim.schedule_send(at)

    def _forget(self, number):
        self.state.pop(number, None)
        self.inflight_at.pop(number, None)
        self.timers.pop(number, None)


# ---------------------------------------------------------------------------
# Получатель
# ---------------------------------------------------------------------------
class Receiver:
    """
    Получатель выбранного протокола.

    Go-Back-N принимает только сегменты, пришедшие по порядку, остальные
    отбрасывает. Selective Repeat буферизует сегменты, пришедшие вне очереди
    внутри окна приёма, и подтверждает каждый из них отдельно.
    """

    def __init__(self, protocol, window_size=3, modulus=6, logger=None):
        self.protocol = protocol
        self.window = window_size
        self.modulus = modulus
        self.logger = logger or Logger()
        self.expected = 0        # следующий ожидаемый сегмент по порядку
        self.buffer = {}         # сегменты, пришедшие вне очереди
        self.delivered = []

    def seq_of(self, number):
        return number % self.modulus

    def ack_for(self, number):
        return Message(MsgType.ACK, self.seq_of(number), number)

    def on_data(self, msg, at):
        """Возвращает список подтверждений, которые нужно отправить в ответ."""
        number = resolve(msg.seq, self.expected - self.window, self.modulus)

        if self.protocol == "GBN":
            if number == self.expected:
                self._deliver(msg, at)
                # кумулятивное подтверждение последнего принятого сегмента
                return [self.ack_for(self.expected - 1)]
            # сегмент пришёл вне очереди или уже был принят: он отбрасывается,
            # подтверждение отправляется за последний принятый по порядку сегмент
            self.logger.log("receiver", "discard", msg.number, msg.seq, at)
            return [self.ack_for(self.expected - 1)]

        # Selective Repeat
        if number < self.expected:
            # повторная передача уже принятого сегмента: подтверждение шлётся снова
            self.logger.log("receiver", "duplicate", msg.number, msg.seq, at)
            return [self.ack_for(number)]
        if number == self.expected:
            self._deliver(msg, at)
            acks = [self.ack_for(number)]
            # освобождаем буфер: сегменты, пришедшие вне очереди, доставляются
            # в правильном порядке и подтверждаются каждый своим ответом
            while self.expected in self.buffer:
                buffered = self.buffer.pop(self.expected)
                self._deliver(buffered, at, True)
                acks.append(self.ack_for(self.expected - 1))
            return acks
        # сегмент пришёл раньше своего времени, но лежит внутри окна приёма:
        # он буферизуется и подтверждается индивидуально
        if number not in self.buffer:
            self.logger.log("receiver", "buffer", number, msg.seq, at)
            self.buffer[number] = msg
        return [self.ack_for(number)]

    def _deliver(self, msg, at, from_buffer=False):
        self.delivered.append(msg.number)
        self.logger.log("receiver", "flush" if from_buffer else "deliver",
                        msg.number, msg.seq, at)
        self.expected += 1


# ---------------------------------------------------------------------------
# Среда передачи
# ---------------------------------------------------------------------------
class Medium:
    """
    Способ доставки пакетов от отправителя получателю и обратно.

    Протоколы ARQ не знают ничего о топологии сети: они лишь передают пакет в
    среду и ждут, что среда вызовет arrive_data / arrive_ack в тот момент,
    когда пакет дойдёт.  Это позволяет запускать одну и ту же реализацию
    протокола и поверх простого ненадёжного канала, и поверх сети
    маршрутизаторов.
    """

    def start(self, sim):
        """
        Начать собственную работу среды.

        Вызывается один раз перед обменом: среда, которой нужно вести свой
        ритм событий (например, периодически шагать сетью), ставит их сюда.
        """

    def send_data(self, msg, at, sim):
        raise NotImplementedError

    def send_ack(self, msg, at, sim):
        raise NotImplementedError

    def on_event(self, payload, sim):
        """Обработать внутреннее событие среды (по умолчанию их нет)."""

    def is_stalled(self, sim):
        """
        Признак тупика среды передачи.

        Среда, которая может потерять связность (например, сеть маршрутизаторов
        после обрыва каналов), сообщает об этом здесь: дальнейшие переотправки
        ничего не изменят, и обмен нужно остановить.  Для простого канала такой
        ситуации не возникает.
        """
        return False

    def channel_stats(self, sim):
        """Сведения о потерях и числе прыжков для отчёта."""
        raise NotImplementedError


class LossyChannelMedium(Medium):
    """Классический ненадёжный канал: пакет теряется с заданной вероятностью."""

    def __init__(self, data_channel, ack_channel):
        self.data_channel = data_channel
        self.ack_channel = ack_channel

    def channel_stats(self, sim):
        return {"data_lost": self.data_channel.lost,
                "ack_lost": self.ack_channel.lost,
                "loss_probability": self.data_channel.loss_probability,
                "hops": 1}

    def send_data(self, msg, at, sim):
        delivered = self.data_channel.transmit(msg)
        arrival = at + sim.tau + sim.propagation
        if delivered is None:
            sim.logger.log("channel", "lost", msg.number, msg.seq, arrival)
            return
        sim.logger.log("channel", "pass", msg.number, msg.seq, arrival)
        sim.arrive_data(delivered, arrival)

    def send_ack(self, msg, at, sim):
        delivered = self.ack_channel.transmit(msg)
        if delivered is None:
            sim.logger.log("channel", "ack-lost", msg.number, msg.seq,
                           at + sim.propagation)
            return
        sim.arrive_ack(delivered, at + sim.propagation)


# ---------------------------------------------------------------------------
# Дискретно-событийная эмуляция передачи одного блока данных
# ---------------------------------------------------------------------------
class Simulation:
    """Обмен между отправителем и получателем до полной доставки блока."""

    # Время передачи одного пакета и задержка распространения, с.  Это значения
    # по умолчанию для простого канала; сеть маршрутизаторов задаёт свои,
    # поскольку пакет проходит несколько каналов связи (см. OspfMedium).
    TAU = 0.01
    PROPAGATION = 0.01
    # тайм-аут выбирается чуть больше времени полного окна «туда и обратно»,
    # как это делается на практике (RTO > SRTT + 4 * RTTVAR)
    RTO_FACTOR = 1.5

    SEND = "send"
    DATA = "data"
    ACK = "ack"
    TIMER = "timer"
    MEDIUM = "medium"      # событие среды передачи (см. Medium)

    @classmethod
    def default_timeout(cls, window_size, tau=None, propagation=None):
        """
        Тайм-аут по умолчанию.

        Он должен превышать время полного обмена окном «туда и обратно», иначе
        отправитель начнёт переотправлять сегменты, которые ещё находятся в
        пути.  Для сети маршрутизаторов время жизни пакета пропорционально
        числу прыжков, поэтому задержку можно передать параметрами.
        """
        tau = cls.TAU if tau is None else tau
        propagation = cls.PROPAGATION if propagation is None else propagation
        rtt = window_size * tau + 2 * propagation
        return round(cls.RTO_FACTOR * rtt, 6)

    def __init__(self, protocol, max_number=100, window_size=3,
                 loss_probability=0.3, timeout=0.2, seed=None,
                 log_events=False, fast_retransmit=False,
                 ack_loss_probability=None, medium=None,
                 tau=None, propagation=None):
        self.protocol = protocol
        self.max_number = max_number
        self.window = window_size
        # размер окна не должен превышать половины количества порядковых номеров
        self.modulus = 2 * window_size

        # времена канала: среда передачи может задать свои
        self.tau = Simulation.TAU if tau is None else tau
        self.propagation = Simulation.PROPAGATION if propagation is None \
            else propagation

        if ack_loss_probability is None:
            # Прямой канал (данные) ненадёжен с вероятностью p. Обратный канал
            # по умолчанию считается надёжным: в классическом анализе ARQ
            # коэффициент эффективности определяется потерями полезных пакетов.
            # Параметр можно задать явно, чтобы проверить чувствительность
            # протоколов к потере подтверждений.
            ack_loss_probability = 0.0

        generator = random.Random(seed)
        self.data_channel = MsgQueue(loss_probability, generator)
        self.ack_channel = MsgQueue(ack_loss_probability, generator)

        self.logger = Logger(enabled=log_events)
        self.sender = Sender(protocol, window_size, self.modulus, timeout,
                             fast_retransmit, self.logger)
        self.receiver = Receiver(protocol, window_size, self.modulus,
                                 self.logger)
        # среда передачи: по умолчанию -- простой ненадёжный канал
        self.medium = medium if medium is not None else \
            LossyChannelMedium(self.data_channel, self.ack_channel)

        self.events = []
        self.counter = 0
        self.now = 0.0
        self.busy_until = 0.0
        self.finished = False
        self.stalled = False       # среда разъединилась, прогресс невозможен

    # ------------------------------------------------------------- события
    def push(self, at, kind, payload=None):
        self.counter += 1
        heapq.heappush(self.events, (at, self.counter, kind, payload))

    def schedule_send(self, at):
        self.push(max(at, self.busy_until), Simulation.SEND, None)

    def arm_timer(self, number, at):
        self.push(at, Simulation.TIMER, number)

    def put_data_on_wire(self, msg, at):
        """Передать пакет в среду; выходной канал занят до at + tau."""
        self.busy_until = at + self.tau
        self.medium.send_data(msg, at, self)

    def transmit_ack(self, msg, at):
        self.medium.send_ack(msg, at, self)

    # ------------------------------------------------------------- доставка
    def arrive_data(self, msg, at):
        """Пакет данных доставлен получателю."""
        self.push(at, Simulation.DATA, msg)

    def arrive_ack(self, msg, at):
        """Подтверждение доставлено отправителю."""
        self.push(at, Simulation.ACK, msg)

    def schedule_medium(self, at, payload):
        """
        Запланировать внутреннее событие среды передачи (шаг сети, обрыв
        канала связи).  События среды попадают в ту же очередь, что и события
        протокола, поэтому все времена согласованы.
        """
        self.push(at, Simulation.MEDIUM, payload)

    # ------------------------------------------------------------------ run
    def run(self, max_steps=2000000):
        self.schedule_send(0.0)
        self.medium.start(self)
        self.stalled = False

        steps = 0
        while self.events and self.sender.base < self.max_number:
            steps += 1
            if steps > max_steps:
                raise RuntimeError("the exchange does not converge")

            at, _, kind, payload = heapq.heappop(self.events)
            self.now = max(self.now, at)

            if kind == Simulation.SEND:
                self.sender.transmit(self.now, self.max_number, self)

            elif kind == Simulation.DATA:
                for ack in self.receiver.on_data(payload, self.now):
                    self.transmit_ack(ack, self.now)

            elif kind == Simulation.ACK:
                self.sender.on_ack(payload, self.now, self.max_number, self)

            elif kind == Simulation.TIMER:
                self.sender.on_timeout(payload, self.now, self)

            elif kind == Simulation.MEDIUM:
                self.medium.on_event(payload, self)
                # среда могла разъединиться: дальнейшие переотправки
                # ничего не изменят
                if self.medium.is_stalled(self):
                    self.stalled = True
                    break

        self.finished = self.sender.base >= self.max_number
        return self.stats()

    def stats(self):
        counts = self.medium.channel_stats(self)
        return {
            "protocol": self.protocol,
            "window_size": self.window,
            "loss_probability": counts["loss_probability"],
            "packets": self.max_number,
            "sent": self.sender.sent,
            # коэффициент эффективности: отношение количества всех переданных
            # пакетов к количеству полезных пакетов
            "k": self.sender.sent / self.max_number,
            "time": self.now,
            "delivered": len(self.receiver.delivered),
            "order_ok": self.receiver.delivered == list(range(self.max_number)),
            "finished": self.finished,
            "stalled": getattr(self, "stalled", False),
            "data_lost": counts["data_lost"],
            "ack_lost": counts["ack_lost"],
            "hops": counts.get("hops", 0),
        }


def simulate(protocol, max_number=100, window_size=3, loss_probability=0.3,
             timeout=None, seed=None, log_events=False, fast_retransmit=False,
             ack_loss_probability=None, medium=None):
    """Один прогон: вернуть статистику передачи и журнал событий."""
    if timeout is None:
        timeout = Simulation.default_timeout(window_size)
    sim = Simulation(protocol, max_number, window_size, loss_probability,
                     timeout, seed, log_events, fast_retransmit,
                     ack_loss_probability, medium)
    stats = sim.run()
    stats["logger"] = sim.logger
    return stats


# ---------------------------------------------------------------------------
# Серия экспериментов
# ---------------------------------------------------------------------------
def _mean(values):
    return sum(values) / len(values)


def sweep_probability(loss_probability_arr, window_size=3, max_number=100,
                      timeout=None, repeats=10, seed0=0,
                      ack_loss_probability=None):
    """
    Средние значения k и t по repeats прогонов для каждой вероятности p.

    Если timeout не задан, используется адаптивный тайм-аут, вычисляемый
    из размера окна (см. Simulation.default_timeout).
    """
    if timeout is None:
        timeout = Simulation.default_timeout(window_size)
    rows = []
    for p in loss_probability_arr:
        row = {"p": p}
        for protocol in ("GBN", "SRP"):
            runs = [simulate(protocol, max_number, window_size, p, timeout,
                             seed=seed0 + r,
                             ack_loss_probability=ack_loss_probability)
                    for r in range(repeats)]
            row[f"{protocol}_k"] = _mean([r["k"] for r in runs])
            row[f"{protocol}_t"] = _mean([r["time"] for r in runs])
            row[f"{protocol}_ok"] = all(r["finished"] and r["order_ok"]
                                        for r in runs)
        rows.append(row)
    return rows


def sweep_window(window_size_arr, loss_probability=0.2, max_number=100,
                 timeout=None, repeats=10, seed0=0,
                 ack_loss_probability=None):
    """Средние значения k и t по repeats прогонов для каждого размера окна."""
    rows = []
    for w in window_size_arr:
        row = {"window": w}
        base = (Simulation.default_timeout(w) if timeout is None else timeout)
        for protocol in ("GBN", "SRP"):
            runs = [simulate(protocol, max_number, w, loss_probability, base,
                             seed=seed0 + r,
                             ack_loss_probability=ack_loss_probability)
                    for r in range(repeats)]
            row[f"{protocol}_k"] = _mean([r["k"] for r in runs])
            row[f"{protocol}_t"] = _mean([r["time"] for r in runs])
            row[f"{protocol}_ok"] = all(r["finished"] and r["order_ok"]
                                        for r in runs)
        rows.append(row)
    return rows


def format_table(rows, first_column, first_column_title=None):
    """Текстовое представление таблицы результатов."""
    title = first_column_title or first_column
    header = [title, "Go-Back-N", "", "Selective Repeat", ""]
    subheader = ["", "k", "t", "k", "t"]
    lines = []
    for row in rows:
        key = row[first_column]
        key_str = f"{key:.1f}" if isinstance(key, float) else str(key)
        lines.append([key_str,
                      f"{row['GBN_k']:.2f}", f"{row['GBN_t']:.2f}",
                      f"{row['SRP_k']:.2f}", f"{row['SRP_t']:.2f}"])
    width = [max(len(str(x)) for x in column)
             for column in zip(*[header, subheader] + lines)]

    def render(columns):
        return "| " + " | ".join(str(c).ljust(w) for c, w in zip(columns, width)) + " |"

    out = [render(header), render(subheader), render(["-" * w for w in width])]
    out += [render(line) for line in lines]
    return "\n".join(out)


if __name__ == "__main__":
    print("Проверка корректности протоколов:")
    for protocol in ("GBN", "SRP"):
        for p in (0.0, 0.3, 0.7):
            stats = simulate(protocol, max_number=50, window_size=3,
                             loss_probability=p, seed=7)
            print(f"  {protocol} p={p}: k={stats['k']:.2f} "
                  f"t={stats['time']:.2f} c, "
                  f"доставлено {stats['delivered']}/{stats['packets']}, "
                  f"порядок соблюдён: {stats['order_ok']}, "
                  f"завершено: {stats['finished']}")

    print()
    print("Зависимость от вероятности потери пакета (window_size = 3):")
    print(format_table(sweep_probability([i / 10 for i in range(10)], 3), "p"))
    print()
    print("Зависимость от размера окна (p = 0.2):")
    print(format_table(sweep_window(range(2, 16), 0.2), "window", "window size"))
    print()
    print("Чувствительность к потере подтверждений (p_данных = 0.3, "
          "window_size = 3):")
    for ack_p in (0.0, 0.1, 0.3):
        rows = sweep_probability([0.3], 3, ack_loss_probability=ack_p,
                                 repeats=10)
        print(f"  p_ack={ack_p}: "
              f"GBN k={rows[0]['GBN_k']:.2f} t={rows[0]['GBN_t']:.2f} | "
              f"SRP k={rows[0]['SRP_k']:.2f} t={rows[0]['SRP_t']:.2f}")
