"""KEY, NOT FOR BUILDERS. Codebase community (question-and-answer site) - unseen check. Declared links only."""
from autorag.tests.anydata_key import q

EXTRA_TRUE_LINKS: list[tuple[str, str, str, str]] = []
ADDITIVITY: dict = {}
QUESTIONS = [
    q("q01", "Number of users", "users", "COUNT(<users.Id>)", "SELECT COUNT(Id) FROM users"),
    q("q02", "Badges per badge name", "badges", "<badges.Name>, COUNT(<badges.Id>)",
      "SELECT Name, COUNT(Id) FROM badges GROUP BY Name", group="<badges.Name>"),
    q("q03", "Comments per post type", "comments", "<posts.PostTypeId>, COUNT(<comments.Id>)",
      "SELECT p.PostTypeId, COUNT(c.Id) FROM comments c JOIN posts p ON p.Id=c.PostId GROUP BY p.PostTypeId",
      tables=("posts",), group="<posts.PostTypeId>", links=(("comments", "PostId", "posts", "Id"),)),
    q("q04", "Votes per vote type", "votes", "<votes.VoteTypeId>, COUNT(<votes.Id>)",
      "SELECT VoteTypeId, COUNT(Id) FROM votes GROUP BY VoteTypeId", group="<votes.VoteTypeId>"),
    q("q05", "Votes per user location", "votes", "<users.Location>, COUNT(<votes.Id>)",
      "SELECT u.Location, COUNT(v.Id) FROM votes v JOIN users u ON u.Id=v.UserId GROUP BY u.Location",
      tables=("users",), group="<users.Location>", links=(("votes", "UserId", "users", "Id"),)),
    q("q06", "Post score per owner location", "posts", "<users.Location>, SUM(<posts.Score>)",
      "SELECT u.Location, SUM(p.Score) FROM posts p JOIN users u ON u.Id=p.OwnerUserId GROUP BY u.Location",
      tables=("users",), group="<users.Location>", meas=(("posts", "Score"),), links=(("posts", "OwnerUserId", "users", "Id"),)),
    q("q07", "Comments per commenter location", "comments", "<users.Location>, COUNT(<comments.Id>)",
      "SELECT u.Location, COUNT(c.Id) FROM comments c JOIN users u ON u.Id=c.UserId GROUP BY u.Location",
      tables=("users",), group="<users.Location>", links=(("comments", "UserId", "users", "Id"),)),
    q("q08", "Badges per user location", "badges", "<users.Location>, COUNT(<badges.Id>)",
      "SELECT u.Location, COUNT(b.Id) FROM badges b JOIN users u ON u.Id=b.UserId GROUP BY u.Location",
      tables=("users",), group="<users.Location>", links=(("badges", "UserId", "users", "Id"),)),
    q("q09", "Post history entries per post type", "postHistory", "<posts.PostTypeId>, COUNT(<postHistory.Id>)",
      "SELECT p.PostTypeId, COUNT(h.Id) FROM postHistory h JOIN posts p ON p.Id=h.PostId GROUP BY p.PostTypeId",
      tables=("posts",), group="<posts.PostTypeId>", links=(("postHistory", "PostId", "posts", "Id"),)),
    q("q10", "Votes per post type", "votes", "<posts.PostTypeId>, COUNT(<votes.Id>)",
      "SELECT p.PostTypeId, COUNT(v.Id) FROM votes v JOIN posts p ON p.Id=v.PostId GROUP BY p.PostTypeId",
      tables=("posts",), group="<posts.PostTypeId>", links=(("votes", "PostId", "posts", "Id"),)),
]
