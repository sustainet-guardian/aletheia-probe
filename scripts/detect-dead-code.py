#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Dead code detection using runtime tracing.

This script:
1. Discovers all functions/methods in src/aletheia_probe/
2. Runs representative CLI commands in real environment
3. Tracks which functions are actually called
4. Reports functions that were never executed

IMPORTANT LIMITATIONS:

This script uses runtime tracing which has inherent limitations:

1. **Inheritance and Polymorphism**:
   When a base class method is overridden in a subclass, runtime tracing sees
   only the concrete class that executes the method, NOT the base class.

   Example:
   - BaseClass.method() is defined but overridden
   - SubClass.method() is the actual implementation
   - At runtime, calls go to SubClass.method()
   - BaseClass.method() appears as DEAD CODE (false positive)

   This affects:
   - Abstract methods in base classes
   - Methods overridden in subclasses
   - Exception __init__ methods called via super().__init__()
   - Interface/protocol methods

2. **Decorator-Replaced Methods**:
   Decorators like @automatic_fallback replace method bodies entirely.
   The original method body is never executed but the method signature
   must exist for the decorator to work.

3. **Dynamic Invocation**:
   Functions called via getattr(), exec(), reflection, or generated code
   are not detected by static tracing.

WHEN TO USE @code_is_used DECORATOR:

Mark functions with @code_is_used from aletheia_probe.utils.dead_code when:
- Functions called by frameworks (e.g., Pydantic validators)
- Dynamically called functions (getattr, reflection, etc.)
- Plugin entry points
- Python magic methods (__init__, __str__, etc.)
- Abstract/base class methods that are overridden
- Methods whose body is replaced by decorators
- Exception __init__ methods called only via super()
- Protocol/interface method definitions

The @code_is_used decorator is a no-op with zero runtime overhead. It only
serves as a marker for this detection script.
"""

import ast
import sys
from pathlib import Path
from types import FrameType
from typing import Any


class FunctionTracer:
    """Trace function calls during execution."""

    # Global reference to active tracer for ThreadPoolExecutor worker initialization
    _active_tracer: "FunctionTracer | None" = None

    def __init__(self, src_root: Path) -> None:
        """Initialize tracer.

        Args:
            src_root: Root directory to trace (src/aletheia_probe/)
        """
        self.src_root = src_root
        self.called_functions: set[tuple[str, str]] = set()

    def trace_function(
        self, frame: FrameType, event: str, arg: Any
    ) -> Any:
        """Trace callback for sys.settrace().

        Args:
            frame: Current stack frame
            event: Trace event type
            arg: Event argument

        Returns:
            Trace function to continue tracing, or None
        """
        if event != "call":
            return self.trace_function

        code = frame.f_code
        filename = code.co_filename

        # Only track calls in src/aletheia_probe/
        if not filename.startswith(str(self.src_root)):
            return self.trace_function

        # Get function name
        func_name = code.co_name

        # Use co_qualname for Python 3.11+ to get the fully qualified name (Class.method)
        # This correctly handles static methods, class methods, and regular methods
        if hasattr(code, "co_qualname"):
            qualified_name = code.co_qualname
        else:
            # Fallback for older Python versions
            # Try to get class name from frame locals
            class_name = None
            if "self" in frame.f_locals:
                class_name = frame.f_locals["self"].__class__.__name__
            elif "cls" in frame.f_locals:
                class_name = frame.f_locals["cls"].__name__

            # Build qualified name
            if class_name:
                qualified_name = f"{class_name}.{func_name}"
            else:
                qualified_name = func_name

        # Get module path relative to src
        try:
            module_path = Path(filename).relative_to(self.src_root.parent)
            module_str = str(module_path).replace("/", ".").replace(".py", "")
        except ValueError:
            # Not in src tree, ignore
            return self.trace_function

        self.called_functions.add((module_str, qualified_name))

        return self.trace_function

    def start(self) -> None:
        """Start tracing."""
        # Set global reference for ThreadPoolExecutor workers
        FunctionTracer._active_tracer = self
        sys.settrace(self.trace_function)

    def stop(self) -> None:
        """Stop tracing."""
        sys.settrace(None)
        FunctionTracer._active_tracer = None

    @staticmethod
    def _worker_thread_initializer() -> None:
        """Initialize tracing in ThreadPoolExecutor worker threads.

        This function is called once in each worker thread to set up tracing.
        """
        tracer = FunctionTracer._active_tracer
        if tracer:
            sys.settrace(tracer.trace_function)


class FunctionDiscoverer:
    """Discover all functions/methods in source code using AST."""

    def __init__(self, src_root: Path) -> None:
        """Initialize discoverer.

        Args:
            src_root: Root directory to analyze (src/aletheia_probe/)
        """
        self.src_root = src_root
        self.all_functions: set[tuple[str, str, int]] = set()
        self.excluded_functions: set[tuple[str, str]] = set()

    def discover(self) -> None:
        """Discover all functions in src directory."""
        for py_file in self.src_root.rglob("*.py"):
            if "__pycache__" in py_file.parts:
                continue

            self._analyze_file(py_file)

    def _analyze_file(self, file_path: Path) -> None:
        """Analyze a Python file for functions.

        Args:
            file_path: Path to Python file
        """
        try:
            source = file_path.read_text()
            tree = ast.parse(source, filename=str(file_path))

            # Get module path
            module_path = file_path.relative_to(self.src_root.parent)
            module_str = str(module_path).replace("/", ".").replace(".py", "")

            # Walk AST and find all function definitions
            self._walk_ast(tree, module_str, None)

        except SyntaxError as e:
            print(f"Warning: Could not parse {file_path}: {e}")

    def _has_code_is_used_decorator(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> bool:
        """Check if function has @code_is_used decorator.

        Args:
            node: Function definition node

        Returns:
            True if function has @code_is_used decorator
        """
        for decorator in node.decorator_list:
            # Handle simple decorator: @code_is_used
            if isinstance(decorator, ast.Name) and decorator.id == "code_is_used":
                return True
            # Handle attribute decorator: @dead_code.code_is_used
            if isinstance(decorator, ast.Attribute):
                if decorator.attr == "code_is_used":
                    return True
        return False

    def _walk_ast(
        self, node: ast.AST, module_str: str, parent_class: str | None
    ) -> None:
        """Recursively walk AST to find functions.

        Args:
            node: AST node to walk
            module_str: Module name
            parent_class: Parent class name if inside a class
        """
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                # Recurse into class with class name as parent
                self._walk_ast(child, module_str, child.name)

            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Found a function/method
                if parent_class:
                    qualified_name = f"{parent_class}.{child.name}"
                else:
                    qualified_name = child.name

                self.all_functions.add((module_str, qualified_name, child.lineno))

                # Check if function is marked as excluded
                if self._has_code_is_used_decorator(child):
                    self.excluded_functions.add((module_str, qualified_name))

                # Don't recurse into nested functions to keep it function-level
                # (user wants function-level, not nested functions)

            else:
                # Continue walking for classes
                if isinstance(node, ast.ClassDef):
                    self._walk_ast(child, module_str, parent_class)


class CLIRunner:
    """Run CLI commands programmatically."""

    def __init__(self) -> None:
        """Initialize CLI runner."""
        import os
        import tempfile
        from pathlib import Path

        # CRITICAL: Set up config file and env vars BEFORE importing CLI
        # The config manager is initialized during CLI import, so this must happen first

        # Set up environment variables to trigger config._parse_env_value
        os.environ["ALETHEIA_PROBE_OUTPUT_VERBOSE"] = "true"
        os.environ["ALETHEIA_PROBE_CACHE_UPDATE_THRESHOLD_DAYS"] = "14"
        os.environ["ALETHEIA_PROBE_HEURISTICS_CONFIDENCE_THRESHOLD"] = "0.8"

        # Create temporary config directory
        config_dir = Path.cwd() / ".aletheia-probe"
        config_dir.mkdir(exist_ok=True)
        # Keep cache, logs and data of the runs in this directory (#1173)
        os.environ["ALETHEIA_PROBE_HOME"] = str(config_dir)

        # Create default config with retraction_watch enabled
        config_default = """cache:
  cleanup_disabled: true
backends:
  doaj:
    enabled: true
  retraction_watch:
    enabled: true
heuristics:
  confidence_threshold: 0.7
  unknown_threshold: 0.25
"""
        self.config_default_path = config_dir / "config-default.yaml"
        with open(self.config_default_path, "w", encoding="utf-8") as f:
            f.write(config_default)

        # Create config with retraction_watch disabled (to trigger cleanup)
        config_disabled = """cache:
  cleanup_disabled: true
backends:
  doaj:
    enabled: true
  bealls:
    enabled: false
heuristics:
  confidence_threshold: 0.7
  unknown_threshold: 0.25
"""
        self.config_disabled_path = config_dir / "config-disabled.yaml"
        with open(self.config_disabled_path, "w", encoding="utf-8") as f:
            f.write(config_disabled)

        # Store paths for cleanup
        self.config_paths = [self.config_default_path, self.config_disabled_path]

        # NOW import CLI - config manager will use the setup we just created
        from click.testing import CliRunner

        from aletheia_probe.cli import main

        self.cli_main = main
        self.runner = CliRunner()

    def run_representative_commands(self) -> None:
        """Run representative commands to exercise code paths."""
        import os
        import tempfile
        from pathlib import Path

        # Create temporary bibtex file with complex entries to trigger parsing
        bibtex_content = """@article{nature2023,
  author = {Smith, John and Doe, Jane and M\\"{u}ller, Anna},
  title = {Test Article with {LaTeX} and $\\alpha$ symbols},
  journal = {{Nature}},
  year = {2023},
  volume = {1},
  pages = {1--10},
  doi = {10.1038/s41586-023-00001-1},
  issn = {0028-0836}
}

@article{jmlr2022,
  author = {Brown, Alice},
  title = {Machine Learning Paper},
  journal = {Journal of Machine Learning Research},
  year = {2022},
  volume = {23},
  pages = {1-50},
  issn = {1532-4435}
}

@inproceedings{icml2023,
  author = {Doe, Jane and O'Brien, Patrick},
  title = {{{Deep Learning}}},
  booktitle = {International Conference on Machine Learning},
  year = {2023},
  pages = {100--110}
}

@inproceedings{neurips2023,
  author = {Kumar, Raj},
  title = {Neural Networks},
  booktitle = {NeurIPS},
  year = {2023}
}

@article{preprint2024,
  author = {Zhang, Wei},
  title = {Preprint Article},
  journal = {arXiv},
  year = {2024},
  eprint = {2401.12345}
}

@article{plos2023,
  author = {Garcia, Maria},
  title = {Biology Paper},
  journal = {PLOS ONE},
  year = {2023},
  doi = {10.1371/journal.pone.0123456},
  issn = {1932-6203}
}

@article{wakefield1998,
  author = {Wakefield, Andrew J and others},
  title = {Ileal-lymphoid-nodular hyperplasia},
  journal = {The Lancet},
  year = {1998},
  doi = {10.1016/S0140-6736(97)11096-0},
  note = {This is a famous retracted article}
}
"""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".bib", delete=False
        ) as tmp:
            tmp.write(bibtex_content)
            bibtex_file = tmp.name

        # Create temporary CSV file for custom list testing
        csv_content = """journal_name,issn,publisher
Test Journal,1234-5679,Test Publisher
Another Journal,9876-5432,Another Publisher
"""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".csv", delete=False
        ) as tmp_csv:
            tmp_csv.write(csv_content)
            csv_file = tmp_csv.name

        # Create temporary JSON file for custom list testing
        json_content = """[
  {
    "journal_name": "JSON Test Journal",
    "issn": "1111-2222",
    "publisher": "JSON Publisher"
  },
  {
    "journal_name": "Second JSON Journal",
    "issn": "3333-4444"
  }
]
"""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as tmp_json:
            tmp_json.write(json_content)
            json_file = tmp_json.name

        # Create temporary BibTeX file for retraction testing
        # This DOI will trigger Crossref API retraction parsing
        retraction_bibtex_content = """@article{retracted2012,
  author = {Test Author},
  title = {Test Retracted Article},
  journal = {JAMA Dermatology},
  year = {2012},
  doi = {10.1001/archdermatol.2012.418}
}
"""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".bib", delete=False
        ) as tmp_retraction:
            tmp_retraction.write(retraction_bibtex_content)
            retraction_bibtex_file = tmp_retraction.name

        try:
            # List of commands to run
            commands = [
                # Add custom lists BEFORE sync to test persistence
                ["custom-list", "add", csv_file, "--list-type", "PREDATORY", "--list-name", "test-csv"],
                ["custom-list", "add", json_file, "--list-type", "SUSPICIOUS", "--list-name", "test-json"],
                # Sync FIRST with retraction_watch enabled - populates data (including custom lists)
                ["--config", str(self.config_default_path), "sync"],
                # Sync AGAIN with bealls disabled - triggers cleanup (remove_source_data)
                ["--config", str(self.config_disabled_path), "sync"],
                # Config operations
                ["--config", str(self.config_default_path), "config"],
                # Cache operations
                ["status"],
                # Journal assessment - legitimate journals
                ["journal", "Nature"],
                ["journal", "Nature", "--verbose"],
                ["journal", "Science", "--format", "json"],
                ["journal", "PLOS ONE", "--verbose", "--format", "json"],
                ["journal", "Cell"],
                # Journal assessment - open access journals
                ["journal", "JMLR"],
                ["journal", "Journal of Machine Learning Research", "--format", "json"],
                # Journal assessment - potentially predatory (if in lists)
                ["journal", "International Journal of Advanced Research"],
                ["journal", "World Journal of Science"],
                # Journal assessment - edge cases and diverse queries
                ["journal", "BMC Medicine"],  # Open access
                ["journal", "Frontiers in Psychology"],  # Large publisher
                ["journal", "IEEE Transactions on Pattern Analysis"],  # IEEE
                ["journal", "Lancet"],  # Well-known medical journal
                ["journal", "Test Journal That Does Not Exist"],  # Non-existent
                # Journal assessment with explicit ISSN (triggers ISSN search path)
                ["journal", "Nature (ISSN: 0028-0836)"],
                ["journal", "JMLR (ISSN: 1532-4435)"],
                ["journal", "PLOS ONE (ISSN: 1932-6203)"],
                # Conference assessment - legitimate
                ["conference", "ICML"],
                ["conference", "ICML", "--verbose"],
                ["conference", "NeurIPS", "--format", "json"],
                ["conference", "International Conference on Machine Learning"],
                # Conference assessment - various formats
                ["conference", "CVPR"],
                ["conference", "ACL", "--verbose"],
                ["conference", "Conference on Computer Vision"],  # Full name
                ["conference", "AAAI"],  # AI conference
                ["conference", "Some Unknown Conference"],  # Non-existent
                # BibTeX batch processing (various options)
                ["bibtex", bibtex_file],
                ["bibtex", bibtex_file, "--format", "json"],
                ["bibtex", bibtex_file, "--verbose"],
                ["bibtex", bibtex_file, "--relax-bibtex"],
                ["bibtex", bibtex_file, "--verbose", "--format", "json"],
                # Status after adding custom lists
                ["status"],
                # Query custom list journals WITH ISSNs (triggers ISSN-based search)
                ["journal", "Test Journal (ISSN: 1234-5679)"],
                ["journal", "JSON Test Journal (ISSN: 1111-2222)"],
                # Acronym operations
                ["acronym", "status"],
                ["acronym", "stats"],
                ["acronym", "list", "--limit", "5"],
                ["acronym", "add", "ICML", "International Conference on Machine Learning", "--entity-type", "conference"],
                ["acronym", "add", "NeurIPS", "Neural Information Processing Systems", "--entity-type", "conference"],
                # Add the same acronym again with an abbreviated name
                ["acronym", "add", "ICML", "International Conf. on Machine Learning", "--entity-type", "conference"],
                ["acronym", "list", "--limit", "10"],
                ["acronym", "list", "--offset", "5", "--limit", "5"],
                # Retraction cache testing - clear cache to force Crossref API path
                # This must run AFTER initial sync to have data to clear
                ["retraction-cache", "clear", "--confirm"],
                # BibTeX with retracted DOI (triggers _parse_crossref_retraction via Crossref API)
                ["bibtex", retraction_bibtex_file],
                # Custom list management operations testing
                ["custom-list", "add", csv_file, "--list-type", "LEGITIMATE", "--list-name", "test-management"],
                ["custom-list", "list"],  # List all custom lists
                ["custom-list", "remove", "test-management", "--confirm"],  # Remove the test list
                ["custom-list", "list"],  # Verify removal
                # Clear operations (at the end)
                ["clear-cache", "--confirm"],
                ["acronym", "clear", "--confirm"],
            ]

            for cmd in commands:
                print(f"Running: aletheia-probe {' '.join(cmd)}")
                try:
                    result = self.runner.invoke(
                        self.cli_main, cmd, catch_exceptions=False
                    )
                    if result.exit_code != 0 and result.exit_code != 1:
                        # Exit code 1 is expected for bibtex with predatory journals
                        print(f"  Warning: Exit code {result.exit_code}")
                except Exception as e:
                    print(f"  Error: {e}")

        finally:
            # Cleanup temp files
            Path(bibtex_file).unlink(missing_ok=True)
            Path(csv_file).unlink(missing_ok=True)
            Path(json_file).unlink(missing_ok=True)
            Path(retraction_bibtex_file).unlink(missing_ok=True)
            # Clean up config files
            for config_path in self.config_paths:
                config_path.unlink(missing_ok=True)
            # Clean up env vars
            for key in [
                "ALETHEIA_PROBE_OUTPUT_VERBOSE",
                "ALETHEIA_PROBE_CACHE_UPDATE_THRESHOLD_DAYS",
                "ALETHEIA_PROBE_HEURISTICS_CONFIDENCE_THRESHOLD",
            ]:
                os.environ.pop(key, None)


def _patch_threadpoolexecutor() -> None:
    """Patch ThreadPoolExecutor to set up tracing in worker threads.

    This monkey-patches concurrent.futures.ThreadPoolExecutor.__init__ to
    automatically add a worker initializer that sets up sys.settrace in each
    worker thread. This is necessary because sys.settrace is thread-local.
    """
    from concurrent.futures import ThreadPoolExecutor

    # Store original __init__
    original_init = ThreadPoolExecutor.__init__

    def patched_init(
        self: ThreadPoolExecutor,
        max_workers: int | None = None,
        thread_name_prefix: str = "",
        initializer: Any = None,
        initargs: tuple[Any, ...] = (),
    ) -> None:
        """Patched __init__ that chains our tracer initializer."""
        # Chain initializers: first call ours, then call user's if provided
        def chained_initializer(*args: Any) -> None:
            # Set up tracing first
            FunctionTracer._worker_thread_initializer()
            # Then call user's initializer if provided
            if initializer is not None:
                initializer(*args)

        # Call original __init__ with our chained initializer
        original_init(
            self,
            max_workers=max_workers,
            thread_name_prefix=thread_name_prefix,
            initializer=chained_initializer,
            initargs=initargs,
        )

    # Replace __init__ with patched version
    ThreadPoolExecutor.__init__ = patched_init  # type: ignore


def _should_ignore(module: str, qualified_name: str) -> bool:
    """Filter universal patterns that should always be ignored.

    Only filters test files and module-level code. Everything else
    must be explicitly marked with @code_is_used decorator.

    Args:
        module: Module name
        qualified_name: Qualified function name

    Returns:
        True if should be ignored
    """
    # Ignore test files (shouldn't be in src but just in case)
    if "test" in module.lower():
        return True

    # Ignore module-level code
    if qualified_name == "<module>":
        return True

    return False


def main() -> None:
    """Main entry point."""
    # Setup paths
    script_dir = Path(__file__).parent
    repo_root = script_dir.parent
    src_root = repo_root / "src" / "aletheia_probe"

    print("=" * 80)
    print("Dead Code Detection - Runtime Tracing")
    print("=" * 80)

    # Step 0: Patch ThreadPoolExecutor BEFORE any imports
    print("\n[0/4] Patching ThreadPoolExecutor for worker thread tracing...")
    _patch_threadpoolexecutor()

    # Step 1: Discover all functions
    print("\n[1/4] Discovering functions in src/aletheia_probe/...")
    discoverer = FunctionDiscoverer(src_root)
    discoverer.discover()
    print(f"Found {len(discoverer.all_functions)} functions/methods")

    # Step 2: Start tracing
    print("\n[2/4] Installing runtime tracer...")
    tracer = FunctionTracer(src_root)
    tracer.start()

    # Step 3: Run commands
    print("\n[3/4] Running representative CLI commands...")
    print("(This will run sync and may take a few minutes)\n")
    try:
        runner = CLIRunner()
        runner.run_representative_commands()
    finally:
        tracer.stop()

    print(f"\nTracked {len(tracer.called_functions)} unique function calls")

    # Step 4: Compare
    print("\n[4/4] Analyzing dead code...")

    # Build lookup of called functions (module, name)
    called_lookup = {(mod, name) for mod, name in tracer.called_functions}

    # Find dead code
    #
    # NOTE: This comparison has known limitations with inheritance and polymorphism.
    # When methods are overridden in subclasses, runtime tracing sees only the
    # concrete class name, not the base class. This causes false positives where
    # base class methods appear as "dead" even though they're called via subclasses.
    #
    # Similarly, decorator-replaced methods (like @automatic_fallback) appear dead
    # because their original body is never executed.
    #
    # Use the @code_is_used decorator to mark such methods and prevent false positives.
    dead_functions = []
    for module, qualified_name, line in discoverer.all_functions:
        if (module, qualified_name) not in called_lookup:
            # Skip if explicitly marked with @code_is_used decorator
            if (module, qualified_name) in discoverer.excluded_functions:
                continue
            # Filter out universal patterns (test files, module-level)
            if not _should_ignore(module, qualified_name):
                dead_functions.append((module, qualified_name, line))

    # Sort and report
    dead_functions.sort()

    print("\n" + "=" * 80)
    print(f"DEAD CODE REPORT: {len(dead_functions)} potentially unused functions")
    print("=" * 80)

    if not dead_functions:
        print("\n✅ No dead code detected!")
        return

    # Group by module
    by_module: dict[str, list[tuple[str, int]]] = {}
    for module, name, line in dead_functions:
        if module not in by_module:
            by_module[module] = []
        by_module[module].append((name, line))

    for module in sorted(by_module.keys()):
        print(f"\n{module}:")
        for name, line in sorted(by_module[module]):
            print(f"  Line {line:4d}: {name}")

    # Summary statistics
    print("\n" + "=" * 80)
    print("Summary:")
    total_funcs = len(discoverer.all_functions)
    print(f"  Total functions discovered: {total_funcs}")
    print(f"  Functions called (runtime trace): {len(tracer.called_functions)}")
    print(f"  Excluded by @code_is_used: {len(discoverer.excluded_functions)}")
    print(f"  Dead code candidates: {len(dead_functions)}")
    
    if total_funcs > 0:
        dead_ratio = len(dead_functions) / total_funcs * 100
        # Coverage = Percentage of discovered functions that are NOT dead candidates
        # (meaning they were either called or explicitly excluded)
        coverage = (total_funcs - len(dead_functions)) / total_funcs * 100
        print(f"  Dead code ratio: {dead_ratio:.1f}%")
        print(f"  Coverage (Discovered - Dead): {coverage:.1f}%")
    else:
        print("  No functions discovered.")

    # Exit with error code if dead code was found
    if dead_functions:
        import sys
        sys.exit(1)


if __name__ == "__main__":
    main()
