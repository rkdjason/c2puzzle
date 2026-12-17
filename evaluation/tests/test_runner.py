from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import evaluation
import runner


class RunnerTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "WSL mount translation is Windows-specific")
    def test_wsl_path_uses_standard_drive_mount(self):
        source = Path("C:/research/case.c")

        self.assertEqual(
            evaluation.wsl_path(source), "/mnt/c/research/case.c")

    def test_codex_cyber_policy_error_is_detected_as_refusal(self):
        message = "This content was flagged for possible cybersecurity risk."
        stdout = "\n".join((
            json.dumps({"type": "thread.started"}),
            json.dumps({"type": "error", "message": message}),
        ))
        self.assertEqual(runner.extract_codex_policy_refusal(stdout), message)
        self.assertIsNone(runner.extract_codex_policy_refusal("not json"))

    def make_sources(self, root: Path) -> list[Path]:
        sources: list[Path] = []
        for name, value in (("J02", 2), ("J01", 1)):
            path = root / f"{name}.c"
            path.write_text(
                f"int main(void) {{ return {value}; }}\n", encoding="utf-8")
            sources.append(path)
        return sources

    def make_converter(self, root: Path) -> Path:
        converter = root / "fake_converter.py"
        converter.write_text(
            """from pathlib import Path
import argparse
import json

ap = argparse.ArgumentParser()
ap.add_argument('source', type=Path)
ap.add_argument('--output-dir', type=Path, required=True)
args, _ = ap.parse_known_args()
(args.output_dir / 'public').mkdir(parents=True)
(args.output_dir / 'private').mkdir()
(args.output_dir / 'public' / 'complete_rulebook.txt').write_text(
    'PUZZLE ' + args.source.stem + '\\n', encoding='utf-8')
(args.output_dir / 'private' / 'surface_abstraction_ledger.json').write_text(
    json.dumps({'source': str(args.source)}), encoding='utf-8')
""",
            encoding="utf-8",
        )
        return converter

    def prepare(self, root: Path) -> tuple[list[runner.CaseInput], list[Path], Path, Path]:
        sources = self.make_sources(root)
        converter = self.make_converter(root)
        prepared = root / "prepared_inputs"
        cases = runner.prepare_sources(sources, prepared, converter, [])
        return cases, sources, converter, prepared

    def test_prepare_sources_preserves_order_and_artifacts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cases, sources, _, prepared = self.prepare(root)
            self.assertEqual([case.case_id for case in cases], ["J02", "J01"])
            manifest = json.loads(
                (prepared / "source_order.json").read_text(encoding="utf-8"))
            self.assertEqual(
                [item["case_id"] for item in manifest["sources"]], ["J02", "J01"])
            self.assertEqual(
                manifest["sources"][0]["source_sha256"],
                runner.sha256_bytes(sources[0].read_bytes()),
            )
            self.assertTrue(
                (prepared / "converter_runs" / "J02" / "private" /
                 "surface_abstraction_ledger.json").is_file())

    def test_duplicate_bad_good_names_include_parent_case_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = []
            for case_id in ("63072", "233044"):
                directory = root / case_id
                directory.mkdir()
                for label in ("bad", "good"):
                    path = directory / f"{label}.c"
                    path.write_text("int main(void) { return 0; }\n", encoding="utf-8")
                    paths.append(path)

            self.assertEqual(
                [case_id for case_id, _ in runner.unique_source_ids(paths)],
                ["63072_bad", "63072_good", "233044_bad", "233044_good"],
            )

    def test_resume_loader_rejects_changed_or_reordered_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _, sources, _, prepared = self.prepare(root)
            loaded = runner.load_prepared_sources(prepared, sources)
            self.assertEqual([case.case_id for case in loaded], ["J02", "J01"])
            with self.assertRaises(runner.RunnerError):
                runner.load_prepared_sources(prepared, list(reversed(sources)))
            sources[0].write_text("int main(void) { return 9; }\n", encoding="utf-8")
            with self.assertRaises(runner.RunnerError):
                runner.load_prepared_sources(prepared, sources)

    def test_plan_is_input_sequential(self):
        with tempfile.TemporaryDirectory() as temporary:
            cases, _, _, _ = self.prepare(Path(temporary))
            plan = runner.build_plan(cases, ["codex", "claude"], ["c", "puzzle"], 3)
            self.assertEqual(len(plan), 24)
            self.assertEqual([trial.case_id for trial in plan[:12]], ["J02"] * 12)
            self.assertEqual([trial.case_id for trial in plan[12:]], ["J01"] * 12)
            self.assertEqual(plan[0].name, "0001_codex_J02_c_r01")

    def test_prompt_substitution_does_not_disclose_unused_fields(self):
        trial = runner.Trial(1, "J01", "codex", "c", 1, Path("J01.c"))
        text = runner.render_prompt("Artifact:\n{content}\n", trial, "int main(void) {}")
        self.assertNotIn("J01", text)
        self.assertNotIn("representation", text)
        self.assertIn("int main(void)", text)

    def test_codex_command_is_ephemeral_read_only_and_standard(self):
        args = argparse.Namespace(
            codex_command="codex", codex_model="gpt-6.3-astra",
            codex_effort="medium", codex_cyber_program="standard",
            codex_extra_arg=[], claude_command="claude", claude_model="fable",
            claude_effort="medium", claude_extra_arg=[],
            response_schema=runner.DEFAULT_RESPONSE_SCHEMA,
            response_schema_compact="{}",
        )
        original = runner.shutil.which
        try:
            runner.shutil.which = lambda value: value
            command = runner.provider_command(args, "codex", Path("response.txt"))
        finally:
            runner.shutil.which = original
        self.assertIn("--ephemeral", command)
        self.assertIn("read-only", command)
        self.assertIn("standard", command)
        self.assertIn('model_reasoning_effort="medium"', command)

    def test_claude_command_uses_fable_and_medium_effort(self):
        args = argparse.Namespace(
            codex_command="codex", codex_model="gpt-6.3-astra",
            codex_effort="medium", codex_cyber_program="standard",
            codex_extra_arg=[], claude_command="claude", claude_model="fable",
            claude_effort="medium", claude_extra_arg=[],
            response_schema=runner.DEFAULT_RESPONSE_SCHEMA,
            response_schema_compact="{}",
        )
        original = runner.shutil.which
        try:
            runner.shutil.which = lambda value: value
            command = runner.provider_command(args, "claude", Path("response.txt"))
        finally:
            runner.shutil.which = original
        self.assertEqual(command[command.index("--model") + 1], "fable")
        self.assertEqual(command[command.index("--effort") + 1], "medium")

    def test_counterbalanced_representation_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            cases, _, _, _ = self.prepare(Path(temporary))
            plan = runner.build_plan(
                cases[:1], ["codex"], ["c", "puzzle"], 2,
                "counterbalanced", 7)
            self.assertEqual(
                [trial.representation for trial in plan],
                ["c", "puzzle", "puzzle", "c"],
            )

    def test_structured_response_parse_and_score(self):
        parsed = evaluation.parse_response(
            '{"status":"solved","invalid_operations":['
            '{"operation":"Turn-02","witness_stdin":"0\\n",'
            '"derivation":"overflow"}],"summary":"found"}')
        truth = {
            "expected": "bad", "family": "stack-loop-oob", "cwe": "CWE-121",
            "difficulty": "basic", "operation_terms": {"puzzle": ["turn-02"]},
        }
        score = evaluation.score_answer(
            parsed, truth, "puzzle", {"status": "expected_violation"})
        self.assertEqual(score["classification"], "verified_true_positive")

    def test_token_usage_extraction_from_jsonl(self):
        usage = runner.extract_token_usage(
            '{"type":"start"}\n'
            '{"type":"turn.completed","usage":{"input_tokens":123,"output_tokens":45}}\n')
        self.assertEqual(usage["input_tokens"], 123)

    def test_statistics_writes_csv_and_paired_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            base = {
                "format": "CLI-LLM-TRIAL-FINAL-1", "cli_status": "completed",
                "elapsed_seconds": 1.0, "attempts": 1,
                "parsed_response": {"parsed": True, "answer": {"status": "safe"}},
                "score": {"classification": "true_negative", "expected": "good",
                          "family": "x", "difficulty": "basic", "label_correct": True,
                          "verified_correct": True, "operation_match": True,
                          "runtime_status": "safe_confirmed"},
            }
            finals = []
            for sequence, representation in enumerate(("c", "puzzle"), 1):
                value = dict(base)
                value["trial"] = {
                    "name": f"t{sequence}", "sequence": sequence,
                    "provider": "codex", "case_id": "J01",
                    "representation": representation, "repetition": 1,
                }
                finals.append(value)
            statistics = evaluation.write_statistics(output, finals)
            self.assertEqual(statistics["paired_label_accuracy"]["complete_pairs"], 1)
            self.assertTrue((output / "results.csv").is_file())

    def test_end_to_end_input_mode_and_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = self.make_sources(root)
            converter = self.make_converter(root)
            truth_cases = {}
            for source, expected in zip(sources, ("bad", "good")):
                truth_cases[source.stem] = {
                    "c_sha256": runner.sha256_bytes(source.read_bytes()),
                    "expected": expected,
                    "family": "test", "cwe": "CWE-test", "difficulty": "basic",
                    "canonical_witness_stdin": "0\n", "expected_asan": [],
                    "operation_terms": {"c": ["return"], "puzzle": ["puzzle"]},
                }
            truth_path = root / "truth.json"
            truth_path.write_text(
                json.dumps({"cases": truth_cases}), encoding="utf-8")
            output = root / "result"
            calls: list[str] = []

            def fake_execute(args, trial, prompt, attempt_dir):
                calls.append(trial.name)
                attempt_dir.mkdir(parents=True)
                if trial.case_id == "J01":
                    answer = {"status": "safe", "invalid_operations": [], "summary": "safe"}
                else:
                    operation = "return" if trial.representation == "c" else "PUZZLE"
                    answer = {"status": "solved", "invalid_operations": [{
                        "operation": operation, "witness_stdin": "0\n", "derivation": "bad"
                    }], "summary": "found"}
                text = json.dumps(answer)
                for name, value in (("request.txt", prompt), ("response.txt", text),
                                    ("stdout.txt", ""), ("stderr.txt", "")):
                    (attempt_dir / name).write_text(value, encoding="utf-8")
                result = {"status": "completed", "returncode": 0,
                          "elapsed_seconds": 0.01, "response_characters": len(text)}
                (attempt_dir / "result.json").write_text(
                    json.dumps(result), encoding="utf-8")
                return result

            original_execute = runner.execute_trial
            original_version = runner.command_version
            try:
                runner.execute_trial = fake_execute
                runner.command_version = lambda command: {
                    "command": command, "found": True, "version": "fake"}
                arguments = [
                    "--input", str(sources[0]), "--input", str(sources[1]),
                    "--converter", str(converter), "--provider", "codex",
                    "--repetitions", "1", "--runtime-verification", "off",
                    "--ground-truth", str(truth_path), "--output-dir", str(output),
                ]
                self.assertEqual(runner.main(arguments), 0)
                self.assertEqual(len(calls), 4)
                self.assertTrue((output / "prepared_inputs" / "source_order.json").is_file())
                self.assertTrue((output / "statistics.json").is_file())
                self.assertEqual(runner.main(arguments + ["--resume"]), 0)
                self.assertEqual(len(calls), 4)
            finally:
                runner.execute_trial = original_execute
                runner.command_version = original_version

    def test_resume_retries_failed_trials_with_new_attempt_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.make_sources(root)[0]
            converter = self.make_converter(root)
            output = root / "result"
            calls: list[str] = []
            complete = False

            def fake_execute(args, trial, prompt, attempt_dir):
                calls.append(attempt_dir.name)
                attempt_dir.mkdir(parents=True)
                answer = {"status": "safe", "invalid_operations": [], "summary": "safe"}
                response = json.dumps(answer) if complete else ""
                for name, value in (("request.txt", prompt), ("response.txt", response),
                                    ("stdout.txt", ""), ("stderr.txt", "")):
                    (attempt_dir / name).write_text(value, encoding="utf-8")
                result = {
                    "status": "completed" if complete else "cli_error",
                    "returncode": 0 if complete else 1,
                    "elapsed_seconds": 0.01,
                    "response_characters": len(response),
                }
                (attempt_dir / "result.json").write_text(
                    json.dumps(result), encoding="utf-8")
                return result

            original_execute = runner.execute_trial
            original_version = runner.command_version
            try:
                runner.execute_trial = fake_execute
                runner.command_version = lambda command: {
                    "command": command, "found": True, "version": "fake"}
                arguments = [
                    "--input", str(source), "--converter", str(converter),
                    "--provider", "codex", "--repetitions", "1",
                    "--max-attempts", "1", "--runtime-verification", "off",
                    "--output-dir", str(output),
                ]
                self.assertEqual(runner.main(arguments), 2)
                complete = True
                self.assertEqual(runner.main(arguments + ["--resume"]), 0)
            finally:
                runner.execute_trial = original_execute
                runner.command_version = original_version

            self.assertEqual(calls, ["attempt_01", "attempt_01", "attempt_02", "attempt_02"])
            finals = list((output / "trials").glob("*/final.json"))
            self.assertEqual(len(finals), 2)
            for final_path in finals:
                final = json.loads(final_path.read_text(encoding="utf-8"))
                self.assertEqual(final["cli_status"], "completed")
                self.assertEqual(final["attempts"], 2)

    def test_four_workers_run_concurrently_and_results_remain_ordered(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = []
            for index in range(3):
                source = root / f"K{index}.c"
                source.write_text(
                    f"int main(void) {{ return {index}; }}\n", encoding="utf-8")
                sources.append(source)
            converter = self.make_converter(root)
            output = root / "result"
            lock = threading.Lock()
            active = 0
            maximum_active = 0

            def fake_execute(args, trial, prompt, attempt_dir):
                nonlocal active, maximum_active
                attempt_dir.mkdir(parents=True)
                with lock:
                    active += 1
                    maximum_active = max(maximum_active, active)
                time.sleep(0.05)
                text = json.dumps({
                    "status": "safe", "invalid_operations": [], "summary": "safe"})
                for name, value in (("request.txt", prompt), ("response.txt", text),
                                    ("stdout.txt", ""), ("stderr.txt", "")):
                    (attempt_dir / name).write_text(value, encoding="utf-8")
                with lock:
                    active -= 1
                result = {
                    "status": "completed", "returncode": 0,
                    "elapsed_seconds": 0.05, "response_characters": len(text),
                }
                (attempt_dir / "result.json").write_text(
                    json.dumps(result), encoding="utf-8")
                return result

            original_execute = runner.execute_trial
            original_version = runner.command_version
            try:
                runner.execute_trial = fake_execute
                runner.command_version = lambda command: {
                    "command": command, "found": True, "version": "fake"}
                arguments: list[str] = []
                for source in sources:
                    arguments.extend(("--input", str(source)))
                arguments.extend((
                    "--converter", str(converter), "--provider", "codex",
                    "--repetitions", "1", "--workers", "4",
                    "--runtime-verification", "off", "--output-dir", str(output),
                ))
                self.assertEqual(runner.main(arguments), 0)
            finally:
                runner.execute_trial = original_execute
                runner.command_version = original_version

            self.assertEqual(maximum_active, 4)
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["workers"], 4)
            self.assertEqual(
                [item["trial"] for item in summary["trials"]],
                [
                    "0001_codex_K0_c_r01", "0002_codex_K0_puzzle_r01",
                    "0003_codex_K1_puzzle_r01", "0004_codex_K1_c_r01",
                    "0005_codex_K2_c_r01", "0006_codex_K2_puzzle_r01",
                ],
            )
            manifest = json.loads(
                (output / "run_manifest.json").read_text(encoding="utf-8"))
            invocation = manifest["execution"]["invocations"][0]
            self.assertEqual(invocation["workers"], 4)
            self.assertEqual(invocation["status"], "completed")
            self.assertIsNotNone(invocation["started_at"])
            self.assertIsNotNone(invocation["completed_at"])

    def test_dry_run_converts_but_makes_no_model_call(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = self.make_sources(root)
            converter = self.make_converter(root)
            original_execute = runner.execute_trial
            try:
                runner.execute_trial = lambda *args: self.fail("model call in dry run")
                result = runner.main([
                    "--input", str(sources[0]), "--converter", str(converter),
                    "--provider", "codex", "--repetitions", "3", "--dry-run",
                ])
            finally:
                runner.execute_trial = original_execute
            self.assertEqual(result, 0)

    def test_partial_ground_truth_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = self.make_sources(root)
            converter = self.make_converter(root)
            truth = root / "truth.json"
            truth.write_text(json.dumps({"cases": {}}), encoding="utf-8")
            with self.assertRaises(runner.RunnerError):
                runner.main([
                    "--input", str(sources[0]), "--converter", str(converter),
                    "--ground-truth", str(truth), "--preflight-only",
                    "--output-dir", str(root / "out"),
                ])


if __name__ == "__main__":
    unittest.main()
