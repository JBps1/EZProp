import unittest
from unittest.mock import patch

import launch_ezprop


class LaunchEzPropTest(unittest.TestCase):
    def test_busy_port_never_starts_a_second_instance(self):
        with (
            patch("launch_ezprop.is_available", return_value=False) as available,
            patch("launch_ezprop.subprocess.Popen") as start,
            patch("builtins.print") as output,
        ):
            self.assertEqual(launch_ezprop.main(), launch_ezprop.ALREADY_OPEN)
        available.assert_called_once_with(5000)
        start.assert_not_called()
        self.assertEqual(output.call_args_list[0].args, ("error: ezprop already open",))
