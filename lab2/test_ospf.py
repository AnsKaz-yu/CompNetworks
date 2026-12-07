"""
Тесты корректности реализации протокола OSPF (лабораторная работа No 2).

Проверяются:

* установление соседства по обмену HELLO;
* сборка топологии выделенным маршрутизатором по LSA-объявлениям;
* совпадение таблиц достижимости с эталонным алгоритмом Дейкстры (networkx);
* перестройка таблиц после обрыва и после восстановления канала связи;
* доставка полезных пакетов по найденным маршрутам.

Запуск:  python test_ospf.py
"""

import random

import networkx as nx

import ospf


def reference_paths(nodes, links, start):
    """Эталонные кратчайшие пути: networkx, единичные веса рёбер."""
    graph = nx.Graph()
    graph.add_nodes_from(nodes)
    graph.add_edges_from(links)
    lengths = nx.single_source_shortest_path_length(graph, start)
    paths = nx.single_source_shortest_path(graph, start)
    return lengths, paths


def is_shortest(path, distance, links, start, destination):
    """
    Проверка, что путь действительно кратчайший.

    В топологиях с циклами кратчайший путь не единственный, поэтому сравнивать
    его с конкретным путём из networkx нельзя: проверяется связность, концы и
    длина.
    """
    if path[0] != start or path[-1] != destination:
        return False
    if len(path) - 1 != distance:
        return False
    allowed = {tuple(sorted(link)) for link in links}
    for a, b in zip(path, path[1:]):
        if tuple(sorted((a, b))) not in allowed:
            return False
    return len(set(path)) == len(path)


def converge(name, size=None, seed=1, max_steps=100):
    network = ospf.build(name, size, seed=seed)
    network.run(max_steps=max_steps)
    return network


def test_adjacency_established():
    """Каждый узел должен установить соседство со всеми физическими соседями."""
    for name, size in (("linear", 4), ("ring", 5), ("star", 4)):
        network = converge(name, size)
        assert network.is_converged(), f"{name}: сеть не сошлась"
        for index in network.nodes:
            router = network.routers[index]
            assert router.adjacency == network.physical_neighbors(index), (
                f"{name}: соседство узла {index} = {sorted(router.adjacency)}, "
                f"ожидалось {sorted(network.physical_neighbors(index))}"
            )
    print("OK  соседство устанавливается во всех топологиях")


def test_topology_matches_links():
    """DR должен восстановить граф, в точности равный набору каналов связи."""
    for name, size in (("linear", 6), ("ring", 6), ("star", 5)):
        network = converge(name, size)
        expected = {index: set() for index in network.nodes}
        for a, b in network.links:
            expected[a].add(b)
            expected[b].add(a)
        for index in network.nodes:
            assert set(network.dr.topology.neighbors(index)) == expected[index], (
                f"{name}: топология узла {index} восстановлена неверно"
            )
    print("OK  выделенный маршрутизатор собирает верную топологию")


def test_routing_tables_match_dijkstra():
    """Таблицы достижимости должны совпадать с эталонными кратчайшими путями."""
    for name, size in (("linear", 5), ("ring", 6), ("star", 5)):
        network = converge(name, size)
        for index in network.nodes:
            lengths, _ = reference_paths(network.nodes, network.links, index)
            table = network.routers[index].table
            for destination in network.nodes:
                if destination == index:
                    continue
                entry = table[destination]
                assert entry["distance"] == lengths[destination], (
                    f"{name}: расстояние {index}->{destination} неверно"
                )
                assert is_shortest(entry["path"], lengths[destination],
                                   network.links, index, destination), (
                    f"{name}: путь {index}->{destination} не кратчайший: "
                    f"{entry['path']}"
                )
                assert entry["next_hop"] == entry["path"][1]
    print("OK  таблицы достижимости совпадают с алгоритмом Дейкстры")


def test_rebuild_after_link_break():
    """После обрыва канала таблицы должны перестроиться за конечное число шагов."""
    for name, size in (("linear", 5), ("ring", 6), ("star", 5)):
        network = converge(name, size)
        a, b = network.links[0]
        network.break_link(a, b)

        remaining = [link for link in network.links if sorted(link) != [a, b]]
        snapshot = network.run(max_steps=100)
        assert snapshot["converged"], f"{name}: таблицы не перестроились"

        for index in network.nodes:
            lengths, _ = reference_paths(network.nodes, remaining, index)
            table = network.routers[index].table
            for destination in network.nodes:
                if destination == index:
                    continue
                entry = table[destination]
                if destination in lengths:
                    assert entry["distance"] == lengths[destination], (
                        f"{name}: после обрыва {a}-{b} расстояние "
                        f"{index}->{destination} неверно"
                    )
                    assert is_shortest(entry["path"], lengths[destination],
                                       remaining, index, destination), (
                        f"{name}: после обрыва {a}-{b} путь "
                        f"{index}->{destination} не кратчайший: {entry['path']}"
                    )
                else:
                    assert entry["distance"] is None, (
                        f"{name}: узел {index} считает достижимым {destination} "
                        f"после обрыва {a}-{b}"
                    )
    print("OK  таблицы перестраиваются после обрыва канала связи")


def test_rebuild_after_link_restore():
    """После восстановления связи таблицы должны вернуться к исходному виду."""
    network = converge("ring", 6)
    before = network.snapshot()["distances"]
    a, b = network.links[0]
    network.break_link(a, b)
    network.run(max_steps=100)
    network.restore_link(a, b)
    network.run(max_steps=100)
    after = network.snapshot()["distances"]
    assert before == after, (
        f"расстояния не восстановились после возврата канала:\n"
        f"{before}\n{after}"
    )
    for index in network.nodes:
        for destination, entry in network.routers[index].table.items():
            assert is_shortest(entry["path"], entry["distance"],
                               network.links, index, destination)
    print("OK  таблицы восстанавливаются после возврата канала связи")


def test_disconnected_component():
    """В линейной топологии обрыв разрывает сеть на две несвязные части."""
    network = converge("linear", 5)
    network.break_link(1, 2)
    snapshot = network.run(max_steps=100)
    assert snapshot["converged"]
    for index in (0, 1):
        for destination in (2, 3, 4):
            assert network.routers[index].table[destination]["distance"] is None
    for index in (2, 3, 4):
        for destination in (0, 1):
            assert network.routers[index].table[destination]["distance"] is None
    assert network.routers[0].table[1]["distance"] == 1
    print("OK  несвязные узлы помечаются недостижимыми")


def test_data_forwarding():
    """Полезный пакет должен дойти по кратчайшему маршруту через транзитные узлы."""
    network = converge("linear", 5)
    delivered = []
    network.inject(0, 4, payload="hello")
    for _ in range(10):
        network.step()
        delivered.extend(network.collect_data())
        if delivered:
            break
    assert len(delivered) == 1, "пакет не доставлен"
    assert delivered[0]["from"] == 0 and delivered[0]["destination"] == 4
    print("OK  пакет данных доставлен по найденному маршруту")


def test_data_forwarding_after_break():
    """После обрыва пакет идёт по обходному пути (кольцо)."""
    network = converge("ring", 5)
    network.break_link(0, 1)
    network.run(max_steps=100)
    # в кольце из 5 узлов путь 0 -> 1 идёт в обход: 0-4-3-2-1
    assert network.routers[0].table[1]["path"] == [0, 4, 3, 2, 1], (
        "в кольце после обрыва путь должен стать длиннее: "
        f"{network.routers[0].table[1]['path']}"
    )

    delivered = []
    network.inject(0, 1, payload="via ring")
    for _ in range(12):
        network.step()
        delivered.extend(network.collect_data())
        if delivered:
            break
    assert len(delivered) == 1, "пакет не дошёл по обходному пути"

    hops = [e for e in network.logger.find(action="data fwd")]
    assert hops, "транзитная пересылка не зафиксирована"
    print("OK  после обрыва пакет доставлен по обходному маршруту")


def test_convergence_criterion():
    """
    Критерий сходимости должен отражать реальное состояние каналов.

    Сразу после обрыва признаки устойчивости не выполняются: узлы ещё видят
    соседа, которого уже нет, а выделенный маршрутизатор держит ребро, которое
    фактически разорвано.  Сходимость наступает, когда восстановленная
    топология совпадает с исправными каналами.
    """
    network = ospf.build("linear", 5, seed=2, log_events=False)
    network.run()
    assert network.is_converged()

    network.break_link(1, 2)
    assert not network.is_stable(), (
        "сразу после обрыва сеть не должна выглядеть устойчивой"
    )
    assert not network.is_converged()

    snapshot = network.run(max_steps=80)
    assert snapshot["converged"], "таблицы не перестроились"

    # восстановленная топология совпадает с фактическими исправными каналами
    actual = {index: set() for index in network.nodes}
    for channel in network.channels:
        if channel.up:
            a, b = channel.endpoints
            actual[a].add(b)
            actual[b].add(a)
    known = {index: set(network.dr.topology.neighbors(index))
             for index in network.nodes}
    assert actual == known
    print("OK  критерий сходимости согласован с состоянием каналов связи")


def test_stochastic_breaks():
    """
    Серия случайных обрывов: протокол должен каждый раз сходиться к корректным
    таблицам достижимости.
    """
    rand = random.Random(42)
    for name, size in (("linear", 5), ("ring", 6), ("star", 5)):
        network = converge(name, size)
        for trial in range(15):
            a, b = rand.choice(network.links)
            broke = network.break_link(a, b)
            if not broke:
                continue
            snapshot = network.run(max_steps=120)
            assert snapshot["converged"], (
                f"{name}: после обрыва {a}-{b} сети не удалось сойтись"
            )
            up_links = [tuple(sorted(channel.endpoints))
                        for channel in network.channels if channel.up]
            for index in network.nodes:
                lengths, _ = reference_paths(network.nodes, up_links, index)
                table = network.routers[index].table
                for destination, entry in table.items():
                    if destination in lengths:
                        assert entry["distance"] == lengths[destination], (
                            f"{name}: прогон {trial}, узел {index}, "
                            f"назначение {destination}: неверное расстояние"
                        )
                        assert is_shortest(entry["path"], lengths[destination],
                                           up_links, index, destination), (
                            f"{name}: прогон {trial}, узел {index}, "
                            f"назначение {destination}: неверный путь"
                        )
                    else:
                        assert entry["distance"] is None
            # восстановление случайного канала, чтобы обрывы накапливались
            if rand.random() < 0.5:
                network.restore_link(a, b)
                network.run(max_steps=120)
    print("OK  случайные обрывы: таблицы всегда корректны")


def test_convergence_time():
    """Время сходимости растёт линейно с числом узлов, а не взрывается."""
    previous = None
    for size in (3, 5, 7, 9):
        network = ospf.build("linear", size, seed=3)
        snapshot = network.run(max_steps=200)
        assert snapshot["converged"]
        steps = snapshot["steps"]
        assert steps <= 2 * size + 6, (
            f"линейная топология n={size}: сходимость за {steps} шагов"
        )
        if previous is not None:
            assert steps - previous <= 3, "сходимость деградирует сверх линейно"
        previous = steps
    print("OK  время сходимости растёт линейно по числу узлов")


def test_hello_period_and_dead_timer():
    """
    Обрыв обнаруживается не мгновенно, а по таймеру соседства:
    через dead_multiplier интервалов рассылки HELLO.
    """
    network = ospf.build("linear", 3, seed=5, hello_period=1.0,
                         dead_multiplier=3)
    network.run(max_steps=50)
    a, b = network.links[0]
    network.break_link(a, b)

    detected = None
    for _ in range(30):
        network.step()
        if b not in network.routers[a].adjacency:
            detected = network.step_number
            break
    assert detected is not None, "обрыв не обнаружен по таймеру соседства"
    assert detected >= 3, (
        f"обрыв обнаружен слишком рано: на шаге {detected}, "
        f"ожидалось не раньше 3"
    )
    print(f"OK  обрыв обнаружен по таймеру соседства на шаге {detected}")


ALL_TESTS = [
    test_adjacency_established,
    test_topology_matches_links,
    test_routing_tables_match_dijkstra,
    test_disconnected_component,
    test_rebuild_after_link_break,
    test_rebuild_after_link_restore,
    test_hello_period_and_dead_timer,
    test_convergence_criterion,
    test_convergence_time,
    test_data_forwarding,
    test_data_forwarding_after_break,
    test_stochastic_breaks,
]


if __name__ == "__main__":
    for test in ALL_TESTS:
        test()
    print(f"\nВсе тесты пройдены ({len(ALL_TESTS)} шт.)")
