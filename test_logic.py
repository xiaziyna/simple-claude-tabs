import os, unittest
import claude_tabs as c
H = str(c.Path.home())
def S(i, cwd, name="", **k): return dict(sessionId=i, cwd=cwd, name=name, startedAt=int(i[1:]), pid=1, **k)
def ids(gs): return sorted(sorted(s["sessionId"] for s in g) for g in gs)

class T(unittest.TestCase):
    def test_labels(self):
        names = ["Today's recipe index", "Garden sensor data for spring", "Update the garden data",
                 "Plan weekly budget", "Fix login bug", ""]
        got = c.auto_labels([S(f"s{i}", H + "/x", n) for i, n in enumerate(names)])
        self.assertEqual(list(got.values()), ["recipe", "garden", "data", "budget", "login", "x"])
    def test_related(self):
        self.assertTrue(c.related("/a/site", "/a/site/api"))
        self.assertFalse(c.related("/a/site", "/a/site2"))
        self.assertFalse(c.related(H, H + "/Documents"))
        self.assertTrue(c.related(H, H))
    def test_group_link_unlink(self):
        ss = [S("s1", "/a"), S("s2", "/a/b"), S("s3", "/z"), S("s4", "/y")]
        links, det = [], []
        self.assertEqual(ids(c.group(ss, links, det)), [["s1", "s2"], ["s3"], ["s4"]])
        links += [["s1", "s3"], ["s3", "s4"]]
        self.assertEqual(ids(c.group(ss, links, det)), [["s1", "s2", "s3", "s4"]])
        c.unlink("s3", links, det)  # the bridge leaves, the rest stays joined
        self.assertEqual(ids(c.group(ss, links, det)), [["s1", "s2", "s4"], ["s3"]])
        c.unlink("s2", links, det)
        self.assertEqual(ids(c.group(ss, links, det)), [["s1", "s4"], ["s2"], ["s3"]])
    def test_states(self):
        v = lambda st, at, seen, **k: c.visible_state(S("s1", "/a", status=st, statusUpdatedAt=at, **k), {"s1": seen})
        self.assertEqual([v("busy", 5, 0), v("idle", 5, 0), v("idle", 5, 9), v("waiting", 5, 9), v("busy", 5, 9, waitingFor="x")],
                         ["thinking", "unread", "idle", "blocked", "blocked"])
    def test_alive(self):
        me = os.getpid()
        self.assertTrue(c.alive(dict(pid=me)))
        self.assertFalse(c.alive(dict(pid=me, procStart="1")))
        self.assertFalse(c.alive(dict(pid=99999999)))

if __name__ == "__main__":
    unittest.main()
