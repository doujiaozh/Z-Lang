import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from zlang.driver import (
    EMULATOR_ENV,
    LEGACY_TOOLCHAIN_BIN_ENV,
    TOOLCHAIN_PATH_ENV,
    emulator_path,
    require_tool,
    tool_path,
    toolchain_search_path,
)
from zlang.errors import ToolNotFoundError, ZLangError


class ToolchainDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.saved = {}
        for name in (TOOLCHAIN_PATH_ENV, LEGACY_TOOLCHAIN_BIN_ENV, EMULATOR_ENV):
            self.saved[name] = os.environ.pop(name, None)

    def tearDown(self):
        for name, value in self.saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_search_path_is_opt_in(self):
        self.assertEqual(toolchain_search_path(), [])

    def test_toolchain_root_adds_bin_subdirectory(self):
        root = os.path.abspath(os.path.join(os.sep, "opt", "riscv"))
        os.environ[TOOLCHAIN_PATH_ENV] = os.path.join(os.sep, "opt", "riscv")
        directories = toolchain_search_path()
        self.assertEqual(directories[0], os.path.join(root, "bin"))
        self.assertEqual(directories[1], root)

    def test_legacy_bin_variable_is_honoured(self):
        legacy = os.path.abspath(os.path.join(os.sep, "opt", "bin"))
        os.environ[LEGACY_TOOLCHAIN_BIN_ENV] = os.path.join(os.sep, "opt", "bin")
        self.assertIn(legacy, toolchain_search_path())

    def test_objcopy_is_found_through_path(self):
        script = "riscv32-unknown-elf-objcopy"
        self.assertIsNotNone(tool_path(script))
        self.assertTrue(os.path.isfile(require_tool(script)))

    def test_missing_tool_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            require_tool("riscv32-unknown-elf-does-not-exist")

    def test_error_message_is_actionable_chinese(self):
        with self.assertRaises(ToolNotFoundError) as caught:
            require_tool("riscv32-unknown-elf-does-not-exist")
        message = str(caught.exception)
        self.assertIn(TOOLCHAIN_PATH_ENV, message)
        self.assertIn("找不到", message)
        self.assertIsInstance(caught.exception, ZLangError)

    def test_environment_override_wins_over_path(self):
        fake = os.path.join("build", "test_frontend", "fake-toolchain", "bin")
        os.makedirs(fake, exist_ok=True)
        binary = os.path.join(fake, "riscv32-unknown-elf-objcopy")
        with open(binary, "w", encoding="utf-8") as handle:
            handle.write("")
        os.environ[TOOLCHAIN_PATH_ENV] = os.path.dirname(os.path.abspath(fake))
        self.assertEqual(os.path.abspath(tool_path("riscv32-unknown-elf-objcopy")),
                         os.path.abspath(binary))

    def test_emulator_environment_override(self):
        os.environ[EMULATOR_ENV] = os.path.abspath(__file__)
        self.assertEqual(emulator_path(), os.path.abspath(__file__))

    def test_emulator_is_discovered(self):
        os.environ[EMULATOR_ENV] = os.path.abspath(__file__)
        self.assertTrue(emulator_path())


if __name__ == "__main__":
    unittest.main(verbosity=2)
