"""Run explicitly on the Compose salt-master: pytest -q test/check_streaming.py."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from pytest_testinfra_exporter.engine import create_backend_url


pytest_plugins = ["pytester"]


@pytest.mark.parametrize("backend", ["mariadb", "postgres"])
def test_result_visible_during_next_test(pytester, pytestconfig, backend):
    run_name = f"streaming-check-{uuid4()}"
    reader = create_engine(create_backend_url(pytestconfig, backend).set(host=backend))

    def read_results():
        query = text("""
            SELECT t.test_name, tr.status, tr.captured_stdout, m.marker_name,
                   r.total_tests, r.passed_count, r.finished_at
            FROM test_runs r JOIN test_results tr ON tr.run_id = r.run_id
            JOIN tests t ON t.id = tr.test_id
            LEFT JOIN test_result_markers m ON m.test_result_id = tr.id
                AND m.marker_name = 'smoke'
            WHERE r.run_name = :name ORDER BY t.test_name
        """)
        with reader.connect() as connection:
            return connection.execute(query, {"name": run_name}).mappings().all()

    class Observer:
        @pytest.fixture
        def committed_results(self):
            return read_results()

    pytester.makeini("[pytest]\nmarkers = smoke: streaming check")
    pytester.makepyfile("""
        import pytest

        @pytest.fixture
        def resource():
            yield
            print("first test teardown")

        @pytest.mark.smoke
        def test_first(resource):
            pass

        def test_second(committed_results):
            first, = committed_results
            assert first['test_name'] == 'test_first'
            assert first['status'] == 'pass'
            assert 'first test teardown' in first['captured_stdout']
            assert first['marker_name'] == 'smoke'
            assert first['total_tests'] == first['passed_count'] == 1
            assert first['finished_at'] is None
    """)
    try:
        result = pytester.runpytest_inprocess(
            "--storage-report", "--storage-migrate", f"--report-backend={backend}",
            f"--{backend}-host={backend}", f"--run-name={run_name}", plugins=[Observer()],
        )
        result.assert_outcomes(passed=2)
        final = read_results()
        assert [row["test_name"] for row in final] == ["test_first", "test_second"]
        assert final[0]["total_tests"] == final[0]["passed_count"] == 2
        assert final[0]["finished_at"] is not None
    finally:
        reader.dispose()
