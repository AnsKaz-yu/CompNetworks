"""
Тесты корректности реализации протоколов ARQ (лабораторная работа No 1).

Проверяются свойства, важные для надёжной доставки:

* блок доставлен целиком и в исходном порядке;
* порядковые номера корректно переносятся через границу окна (wrap-around);
* Selective Repeat не передаёт повторно безошибочно принятые сегменты;
* Go-Back-N переотправляет всё окно целиком;
* размер окна не превышает половины пространства номеров;
* рост числа передач согласован с теоретической оценкой 1 / (1 - p).

Запуск:  python test_arq.py
"""

import random

import arq


def run(protocol, p, window=3, packets=60, seed=None, **kwargs):
    return arq.simulate(protocol, max_number=packets, window_size=window,
                        loss_probability=p, seed=seed, log_events=True, **kwargs)


def test_delivery_complete_and_ordered():
    """Блок должен доставляться целиком и в исходном порядке при любом p."""
    for protocol in ("GBN", "SRP"):
        for p in (0.0, 0.1, 0.3, 0.5, 0.7, 0.9):
            for seed in range(8):
                stats = run(protocol, p, seed=seed)
                assert stats["finished"], (
                    f"{protocol} p={p} seed={seed}: обмен не завершился"
                )
                assert stats["delivered"] == stats["packets"], (
                    f"{protocol} p={p} seed={seed}: доставлено "
                    f"{stats['delivered']} из {stats['packets']}"
                )
                assert stats["order_ok"], (
                    f"{protocol} p={p} seed={seed}: нарушен порядок доставки"
                )
    print("OK  блок доставляется целиком и по порядку")


def test_no_duplicates_in_delivery():
    """Приёмник не должен доставлять один и тот же сегмент дважды."""
    for protocol in ("GBN", "SRP"):
        for seed in range(10):
            stats = run(protocol, 0.4, seed=seed)
            events = stats["logger"].events
            delivered = [e["number"] for e in events
                         if e["actor"] == "receiver"
                         and e["action"] in ("deliver", "flush")]
            assert len(delivered) == len(set(delivered)), (
                f"{protocol} seed={seed}: сегмент доставлен повторно"
            )
    print("OK  повторная доставка одного сегмента исключена")


def test_sequence_numbers_wrap_around():
    """
    Нумерация должна корректно переноситься через границу окна.

    Для этого блок заведомо длиннее пространства порядковых номеров.
    """
    for protocol in ("GBN", "SRP"):
        for window in (2, 3, 5):
            stats = run(protocol, 0.3, window=window, packets=10 * window)
            assert stats["finished"] and stats["order_ok"], (
                f"{protocol} window={window}: ошибка при переходе через "
                f"границу нумерации"
            )
    print("OK  порядковые номера корректно переносятся через границу окна")


def test_srp_no_useless_retransmission():
    """
    Selective Repeat не должен переотправлять сегмент, подтверждение на который
    уже было получено отправителем: таймер слота сбрасывается по ACK.
    """
    for seed in range(30):
        stats = run("SRP", 0.3, window=3, seed=seed)
        events = stats["logger"].events

        last_send = {}
        for event in events:
            if event["actor"] == "sender" and event["action"] == "send":
                last_send[event["number"]] = event["time"]
            if event["actor"] == "sender" and event["action"] == "ack":
                # подтверждение получено: сегмент больше передаваться не должен
                last_send.pop(event["number"], None)
            if event["actor"] == "sender" and event["action"] == "timeout":
                assert event["number"] in last_send, (
                    f"seed={seed}: Selective Repeat переотправил уже "
                    f"подтверждённый сегмент {event['number']}"
                )
    print("OK  Selective Repeat не переотправляет подтверждённые сегменты")


def test_gbn_retransmits_whole_window():
    """
    В Go-Back-N после потери сегмента переотправляется весь набор
    неподтверждённых сегментов, а не один.
    """
    found = False
    for seed in range(200):
        stats = run("GBN", 0.3, window=4, packets=12, seed=seed)
        events = stats["logger"].events
        for i, event in enumerate(events):
            if event["actor"] == "sender" and event["action"] == "go-back-n":
                # сразу после переотправки окна идут подряд несколько send
                following = [e for e in events[i + 1:i + 5]
                             if e["actor"] == "sender" and e["action"] == "send"]
                if len(following) >= 2:
                    numbers = [e["number"] for e in following]
                    assert numbers == sorted(numbers), (
                        "Go-Back-N переотправляет сегменты не по порядку"
                    )
                    found = True
                    break
        if found:
            break
    assert found, "не найден прогон с переотправкой окна в Go-Back-N"
    print("OK  Go-Back-N переотправляет всё окно целиком")


def test_efficiency_matches_theory():
    """
    Коэффициент эффективности должен лежать между двумя теоретическими оценками.

    Нижняя граница 1 / (1 - p) -- физический минимум: чтобы доставить один
    полезный пакет по каналу с вероятностью ошибки p, в среднем требуется
    1 / (1 - p) передач.

    Верхняя граница -- формула Таненбаума для протокола со скользящим окном
    размера N: GBN передаёт (1 + N p) / (1 - p), SRP -- (1 + (N - 1) p) / (1 - p).
    Она предполагает, что при потере переотправляется всё полное окно, поэтому
    является верхней оценкой: в конце блока и сразу после подтверждения окно
    заполнено не полностью, и реальные передачи меньше.
    """
    formulas = {
        "GBN": lambda p, n: (1 + n * p) / (1 - p),
        "SRP": lambda p, n: (1 + (n - 1) * p) / (1 - p),
    }
    window = 4
    for protocol in ("GBN", "SRP"):
        for p in (0.1, 0.3, 0.5, 0.7, 0.8):
            values = [run(protocol, p, window=window, packets=100, seed=s)["k"]
                      for s in range(20)]
            measured = sum(values) / len(values)
            lower = 1.0 / (1.0 - p)
            upper = formulas[protocol](p, window)
            assert measured >= lower * 0.98, (
                f"{protocol} p={p}: k={measured:.2f} ниже физического минимума "
                f"{lower:.2f}"
            )
            assert measured <= upper * 1.05, (
                f"{protocol} p={p}: k={measured:.2f} выше теоретической оценки "
                f"{upper:.2f}"
            )
    print("OK  коэффициент эффективности лежит между теоретическими оценками")


def test_srp_more_efficient_than_gbn():
    """
    Selective Repeat должен требовать заметно меньше передач, чем Go-Back-N,
    при одинаковых параметрах: он переотправляет только потерянные сегменты.
    """
    for window in (4, 8):
        for p in (0.3, 0.5, 0.7):
            gbn = sum(run("GBN", p, window=window, packets=100, seed=s)["k"]
                      for s in range(15)) / 15
            srp = sum(run("SRP", p, window=window, packets=100, seed=s)["k"]
                      for s in range(15)) / 15
            assert srp < gbn, (
                f"window={window} p={p}: SRP k={srp:.2f} не лучше "
                f"GBN k={gbn:.2f}"
            )
    print("OK  Selective Repeat эффективнее Go-Back-N по числу передач")


def test_zero_loss_is_optimal():
    """Без потерь обмен вырождается в одну передачу каждого сегмента."""
    for protocol in ("GBN", "SRP"):
        stats = run(protocol, 0.0, window=4, packets=40)
        assert stats["k"] == 1.0, f"{protocol}: при p=0 k != 1"
        assert stats["sent"] == stats["packets"]
        assert stats["finished"] and stats["order_ok"]
    print("OK  при отсутствии потерь каждый сегмент передаётся один раз")


def test_window_respects_number_space():
    """
    Размер окна не должен превышать половины пространства порядковых номеров,
    иначе окно нового поколения может перекрыть старое.
    """
    for protocol in ("GBN", "SRP"):
        for window in range(2, 9):
            sim = arq.Simulation(protocol, max_number=30, window_size=window,
                                 loss_probability=0.3, seed=1)
            assert sim.modulus == 2 * window, (
                f"{protocol}: пространство номеров {sim.modulus} не равно "
                f"2 * window_size"
            )
            stats = sim.run()
            assert stats["finished"] and stats["order_ok"], (
                f"{protocol} window={window}: окно перекрывает само себя"
            )
    print("OK  размер окна не превышает половины пространства номеров")


def test_time_grows_with_loss():
    """Время передачи должно монотонно расти с ростом вероятности потерь."""
    for protocol in ("GBN", "SRP"):
        previous = -1.0
        for p in (0.0, 0.1, 0.2, 0.3, 0.4, 0.5):
            values = [run(protocol, p, window=3, packets=100, seed=s)["time"]
                      for s in range(12)]
            mean = sum(values) / len(values)
            assert mean > previous, (
                f"{protocol}: время не растёт при p={p} ({mean:.2f} <= {previous:.2f})"
            )
            previous = mean
    print("OK  время передачи монотонно растёт с вероятностью потерь")


def test_channel_is_sequential():
    """
    Канал связи последовательный: два пакета не могут передаваться одновременно,
    поэтому моменты отправений различаются не меньше, чем на время передачи.
    """
    for protocol in ("GBN", "SRP"):
        stats = run(protocol, 0.3, window=4, packets=40, seed=3)
        times = sorted(e["time"] for e in stats["logger"].events
                       if e["actor"] == "sender" and e["action"] == "send")
        for a, b in zip(times, times[1:]):
            assert b - a >= arq.Simulation.TAU - 1e-12, (
                f"{protocol}: пакеты переданы одновременно в момент {a}"
            )
    print("OK  канал связи последовательный, передачи не накладываются")


def test_ack_loss_handled():
    """Потеря подтверждения не должна приводить к зависанию обмена."""
    for protocol in ("GBN", "SRP"):
        for p_ack in (0.1, 0.3):
            for seed in range(6):
                stats = run(protocol, 0.3, window=3, packets=40, seed=seed,
                            ack_loss_probability=p_ack)
                assert stats["finished"], (
                    f"{protocol} p_ack={p_ack} seed={seed}: обмен завис"
                )
                assert stats["order_ok"]
    print("OK  потеря подтверждений обрабатывается корректно")


ALL_TESTS = [
    test_delivery_complete_and_ordered,
    test_no_duplicates_in_delivery,
    test_sequence_numbers_wrap_around,
    test_zero_loss_is_optimal,
    test_channel_is_sequential,
    test_window_respects_number_space,
    test_srp_no_useless_retransmission,
    test_gbn_retransmits_whole_window,
    test_efficiency_matches_theory,
    test_srp_more_efficient_than_gbn,
    test_time_grows_with_loss,
    test_ack_loss_handled,
]


if __name__ == "__main__":
    for test in ALL_TESTS:
        test()
    print(f"\nВсе тесты пройдены ({len(ALL_TESTS)} шт.)")
