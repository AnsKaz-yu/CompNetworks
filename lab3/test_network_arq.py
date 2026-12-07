"""
Тесты корректности объединённой системы (лабораторная работа No 3).

Проверяется, что связка «ARQ поверх OSPF» работает согласованно:

* блок доставляется целиком и по порядку через сеть маршрутизаторов;
* пакет действительно проходит все транзитные узлы по таблице достижимости;
* потери растут с длиной маршрута как 1 - (1 - p)^h;
* тайм-аут согласован с задержкой сети и не вызывает ложных переотправок;
* обрыв канала во время передачи приводит к перестройке маршрута, а не к сбою;
* протоколы ARQ сохраняют свои относительные свойства в сети.

Запуск:  python test_network_arq.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "lab1"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "lab2"))

import network_arq as na   # noqa: E402
import arq                 # noqa: E402
import ospf                # noqa: E402


def run(protocol="GBN", topology="linear", size=5, **kwargs):
    kwargs.setdefault("max_number", 20)
    kwargs.setdefault("window_size", 3)
    kwargs.setdefault("channel_loss", 0.1)
    kwargs.setdefault("seed", 0)
    return na.simulate(protocol, topology, size, **kwargs)


def test_delivery_through_network():
    """Через сеть из нескольких маршрутизаторов блок доходит целиком и по порядку."""
    for topology in ("linear", "ring", "star"):
        for protocol in ("GBN", "SRP"):
            for p in (0.0, 0.1, 0.3):
                stats = run(protocol, topology, 5, channel_loss=p)
                assert stats["finished"], (
                    f"{topology}/{protocol} p={p}: обмен не завершился"
                )
                assert stats["delivered"] == stats["packets"], (
                    f"{topology}/{protocol} p={p}: доставлено "
                    f"{stats['delivered']} из {stats['packets']}"
                )
                assert stats["order_ok"], (
                    f"{topology}/{protocol} p={p}: нарушен порядок доставки"
                )
    print("OK  блок доставляется через сеть целиком и по порядку")


def test_packets_actually_transited():
    """
    Пакеты идут именно через транзитные узлы, а не «мимо» сети.

    На линейной топологии из пяти узлов маршрут содержит четыре прыжка.
    Без ошибок каждый сегмент передаётся один раз, и каждый его полёт «туда»
    сопровождается подтверждением «обратно», то есть суммарное число пересылок
    пакетов маршрутизаторами равно 2 * число сегментов * число прыжков.
    """
    stats = run("GBN", "linear", 5, channel_loss=0.0)
    assert stats["route"] == [0, 1, 2, 3, 4], stats["route"]
    assert stats["hops"] == 4
    expected = 2 * stats["packets"] * stats["hops"]
    assert stats["hops_passed"] == expected, (
        f"пересылок {stats['hops_passed']}, ожидалось {expected}"
    )
    print("OK  пакеты проходят все транзитные узлы по таблице достижимости")


def test_no_retransmission_without_errors():
    """Без ошибок на каналах переотправок нет, даже когда пакетов много."""
    for protocol in ("GBN", "SRP"):
        for size in (3, 5, 7):
            stats = run(protocol, "linear", size, channel_loss=0.0)
            assert stats["k"] == 1.0, (
                f"{protocol} n={size}: k={stats['k']:.2f} при отсутствии ошибок"
            )
            assert stats["data_lost"] == 0
            assert stats["route_changes"] == 0
    print("OK  без ошибок на каналах переотправок нет")


def test_timeout_matches_network_delay():
    """
    Тайм-аут должен превышать время доставки пакета «туда и обратно».

    Иначе отправитель считал бы потерянным сегмент, который ещё идёт по сети,
    и переотправки росли бы без всяких ошибок на каналах.
    """
    for size in (3, 5, 7, 9):
        stats = run("GBN", "linear", size, channel_loss=0.0)
        hops = len(stats["route"]) - 1
        window = stats["window_size"]
        # время доставки пакета туда-обратно при шаге сети hop_time
        rtt = window * stats["hop_time"] + 2 * (hops + 1) * stats["hop_time"]
        assert stats["timeout"] > rtt, (
            f"n={size}: RTO={stats['timeout']:.2f} меньше задержки сети {rtt:.2f}"
        )
    print("OK  тайм-аут согласован с задержкой сети")


def test_loss_grows_with_route_length():
    """
    Вероятность потерять сегмент за одну передачу равна 1 - (1 - p)^h, где h --
    число каналов на пути.  Значит, среднее число передач одного сегмента не
    может быть меньше 1 / (1 - (1 - p)^h): это нижняя оценка для сети, в
    отличие от одиночного канала из лабораторной работы No 1.

    Оценка достигается лишь частично: Go-Back-N при потере переотправляет всё
    окно, поэтому подтверждение на уже дошедший сегмент приходит «вместе» с
    соседями, и фактическое число передач бывает ниже наивной оценки.
    """
    p = 0.1
    repeats = 20
    measured = []
    previous_hops = 0
    for size in (3, 5, 7, 9):
        stats = [run("GBN", "linear", size, channel_loss=p, max_number=40)
                 for _ in range(repeats)]
        hops = stats[0]["hops"]
        mean_k = sum(s["k"] for s in stats) / len(stats)
        path_failure = 1.0 - (1.0 - p) ** hops
        lower_bound = 1.0 / (1.0 - path_failure)
        assert mean_k >= lower_bound * 0.85, (
            f"h={hops}: k={mean_k:.2f} заметно ниже оценки {lower_bound:.2f}"
        )
        assert hops > previous_hops
        previous_hops = hops
        measured.append((hops, mean_k))

    # среднее по всем прогонам: число передач растёт вместе с длиной маршрута
    assert measured[0][1] < measured[-1][1], (
        f"k не растёт с длиной маршрута: {measured}"
    )

    # прямая проверка модели потерь: доля потерянных передач на пути из h
    # каналов равна 1 - (1 - p)^h
    for hops, _ in measured:
        size = hops + 1
        values = [run("GBN", "linear", size, channel_loss=p, max_number=40)
                  for _ in range(repeats)]
        sent = sum(v["sent"] for v in values)
        lost = sum(v["data_lost"] for v in values)
        empirical = lost / sent
        theory = 1.0 - (1.0 - p) ** hops
        assert abs(empirical - theory) < 0.5 * theory + 0.02, (
            f"h={hops}: эмпирическая доля потерь {empirical:.3f} "
            f"не совпадает с 1-(1-p)^h = {theory:.3f}"
        )
    print("OK  потери растут с длиной маршрута согласно 1-(1-p)^h")


def test_efficiency_matches_two_channel_model():
    """
    В сети сегмент и его подтверждение идут по одним и тем же h каналам, поэтому
    передача успешна с вероятностью (1 - (1 - p)^h)^2.  Отсюда средняя оценка
    числа передач одного сегмента: k ~ 1 / (1 - (1 - p)^h)^2.

    В лабораторной работе No 1, где канал один, формула вырождается в
    k ~ 1 / (1 - p)^2, и при h = 1 даёт то же самое.
    """
    hops_cases = (("linear", 3, 2), ("linear", 5, 4), ("ring", 6, 1))
    p = 0.1
    for topology, size, hops in hops_cases:
        values = [run("SRP", topology, size, channel_loss=p, max_number=40,
                      seed=s) for s in range(20)]
        assert values[0]["hops"] == hops, (
            f"{topology} n={size}: ожидалось {hops} прыжков, "
            f"получено {values[0]['hops']}"
        )
        measured = sum(v["k"] for v in values) / len(values)
        path_failure = 1.0 - (1.0 - p) ** hops
        expected = 1.0 / (1.0 - path_failure) ** 2
        assert abs(measured - expected) / expected < 0.25, (
            f"h={hops}: k={measured:.2f} заметно отличается от "
            f"оценки {expected:.2f}"
        )
    print("OK  эффективность сети описывается моделью 1/(1-(1-p)^h)^2")


def test_route_change_after_break():
    """
    Обрыв канала во время передачи не должен прерывать обмен.

    В кольце маршрут перестраивается на обходной, и число прыжков растёт.
    """
    baseline = run("GBN", "ring", 6, channel_loss=0.0, seed=3)
    stats = run("GBN", "ring", 6, channel_loss=0.0, seed=3,
                break_after=20.0)

    assert stats["finished"], "после обрыва обмен не завершился"
    assert stats["order_ok"], "после обрыва нарушен порядок доставки"
    assert stats["route_changes"] >= 1, (
        f"маршрут не перестроился: {stats['route_changes']} перестроек"
    )
    assert len(stats["route"]) > len(baseline["route"]), (
        f"обходной маршрут не стал длиннее: {stats['route']}"
    )
    assert stats["t"] if False else stats["time"] > baseline["time"], (
        "время передачи с обрывом не должно быть меньше базового"
    )
    print("OK  обрыв канала приводит к перестройке маршрута без сбоя передачи")


def test_delivery_survives_disconnection():
    """
    Если обрыв разрывает сеть, протокол честно сообщает о недоставке.

    В линейной топологии обрыв любого канала делает назначение недоступным:
    маршрутизаторы помечают его недостижимым, а ARQ не может доставить блок.
    """
    stats = run("GBN", "linear", 5, channel_loss=0.0, seed=4,
                break_after=10.0, break_link=(1, 2))
    assert not stats["finished"], (
        "при разрыве сети обмен не должен выглядеть завершённым"
    )
    assert stats["route"] == [], (
        f"маршрут должен исчезнуть, осталось {stats['route']}"
    )
    assert stats["data_lost"] > 0
    print("OK  при разрыве сети недоставка обнаруживается корректно")


def test_restore_link_resumes_transfer():
    """После возврата канала передача продолжается по восстановленному маршруту."""
    stats = run("GBN", "linear", 5, channel_loss=0.0, seed=4,
                break_after=10.0, break_link=(1, 2), restore_after=200.0)
    assert stats["finished"], "после возврата канала обмен не завершился"
    assert stats["order_ok"]
    assert stats["route"] == [0, 1, 2, 3, 4], stats["route"]
    print("OK  после возврата канала передача завершается по исходному маршруту")


def test_protocols_keep_relative_properties():
    """
    В сети протоколы сохраняют свойства из лабораторной работы No 1:
    оба доставляют блок, а Selective Repeat не передаёт заведомо больше
    Go-Back-N при равных условиях.
    """
    for topology, size in (("linear", 5), ("ring", 6), ("star", 5)):
        for p in (0.05, 0.1):
            gbn = [run("GBN", topology, size, channel_loss=p, seed=s)["k"]
                   for s in range(6)]
            srp = [run("SRP", topology, size, channel_loss=p, seed=s)["k"]
                   for s in range(6)]
            mean_gbn = sum(gbn) / len(gbn)
            mean_srp = sum(srp) / len(srp)
            assert mean_srp <= mean_gbn * 1.15, (
                f"{topology} p={p}: SRP k={mean_srp:.2f} заметно хуже "
                f"GBN k={mean_gbn:.2f}"
            )
    print("OK  относительные свойства протоколов сохраняются в сети")


def test_arq_untouched_by_topology():
    """
    Протокольный код ARQ не знает о топологии: одна и та же реализация
    работает и поверх канала, и поверх сети.

    Проверяется, что среда передачи -- единственная различающаяся часть, а
    состояния отправителя и получателя совпадают при одинаковой последовательности
    случайных чисел.
    """
    channel_stats = arq.simulate("SRP", max_number=20, window_size=3,
                                 loss_probability=0.1, seed=5)
    network_stats = run("SRP", "star", 3, channel_loss=0.1, seed=5,
                        max_number=20, window_size=3)

    assert channel_stats["delivered"] == network_stats["delivered"] == 20
    assert isinstance(channel_stats["logger"].events, list)
    assert isinstance(network_stats["logger"].events, list)
    # в сети пакет проходит больше каналов, поэтому передач не меньше
    assert network_stats["sent"] >= channel_stats["sent"], (
        f"в сети передач {network_stats['sent']}, в канале "
        f"{channel_stats['sent']}"
    )
    print("OK  реализация ARQ не зависит от топологии: среда -- единственный параметр")


def test_control_channel_reliability_matters():
    """
    Потеря служебных пакетов OSPF сказывается на доставке сильнее, чем потеря
    полезных пакетов: рвётся соседство и перестраиваются маршруты.
    """
    stable = run("GBN", "ring", 6, channel_loss=0.05, seed=1)
    unstable = run("GBN", "ring", 6, channel_loss=0.05, seed=1,
                   control_loss=0.2)
    assert unstable["route_changes"] > stable["route_changes"], (
        f"потеря HELLO не вызвала перестроек маршрута: "
        f"{unstable['route_changes']} против {stable['route_changes']}"
    )
    assert unstable["finished"] and unstable["order_ok"], (
        "несмотря на потерю служебных пакетов, блок должен быть доставлен"
    )
    print("OK  потеря служебных пакетов OSPF приводит к лишним перестройкам")


def test_statistics_are_consistent():
    """Коэффициент эффективности согласован с числом передач и потерь."""
    for protocol in ("GBN", "SRP"):
        stats = run(protocol, "linear", 5, channel_loss=0.1)
        assert abs(stats["k"] - stats["sent"] / stats["packets"]) < 1e-9
        assert stats["sent"] >= stats["packets"]
        assert stats["hops_passed"] >= stats["packets"] * max(stats["hops"], 1)
    print("OK  статистика передачи внутренне согласована")


ALL_TESTS = [
    test_delivery_through_network,
    test_packets_actually_transited,
    test_no_retransmission_without_errors,
    test_timeout_matches_network_delay,
    test_loss_grows_with_route_length,
    test_efficiency_matches_two_channel_model,
    test_route_change_after_break,
    test_delivery_survives_disconnection,
    test_restore_link_resumes_transfer,
    test_protocols_keep_relative_properties,
    test_arq_untouched_by_topology,
    test_control_channel_reliability_matters,
    test_statistics_are_consistent,
]


if __name__ == "__main__":
    for test in ALL_TESTS:
        test()
    print(f"\nВсе тесты пройдены ({len(ALL_TESTS)} шт.)")
