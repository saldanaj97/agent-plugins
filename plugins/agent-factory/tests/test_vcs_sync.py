from unittest import mock

from helpers import FactoryTestCase


class VcsSyncClosesPrsAtEveryLevel(FactoryTestCase):
    """Regression: at vcs.level=off, vcs sync used to skip the project entirely, so the
    factory's merged pull requests stayed tracked forever and no outcome was recorded."""

    def test_off_level_still_runs_prs_sync(self):
        from agent_factory import vcs, prs
        root = self.make_repo(remote="https://github.com/o/r.git")
        key = self.register(root)
        with mock.patch.object(prs, "sync", return_value=(["PR 1 o/r: merged"], False)) as ps:
            lines, failed = vcs.sync([key])
        ps.assert_called_once_with(project=key)
        self.assertFalse(failed)
        self.assertTrue(any("learning is off" in l for l in lines))
        self.assertTrue(any("[prs] PR 1 o/r: merged" in l for l in lines))
