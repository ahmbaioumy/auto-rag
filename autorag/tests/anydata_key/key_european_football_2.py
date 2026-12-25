"""KEY, NOT FOR BUILDERS. European football (sport)."""
from autorag.tests.anydata_key import q

# Undeclared in the original but true by meaning (written before the run).
EXTRA_TRUE_LINKS = [("Match", "league_id", "League", "id"), ("Match", "country_id", "Country", "id")]
ADDITIVITY = {("Match", "home_team_goal"): "additive", ("Match", "away_team_goal"): "additive", ("Player_Attributes", "overall_rating"): "non-additive",
              ("Player", "height"): "non-additive", ("Player", "weight"): "non-additive", ("Team_Attributes", "buildUpPlaySpeed"): "non-additive"}
QUESTIONS = [
    q("q01", "Number of matches", "Match", "COUNT(<Match.id>)", "SELECT COUNT(id) FROM \"Match\""),
    q("q02", "Matches per league", "Match", "<League.name>, COUNT(<Match.id>)",
      'SELECT l.name, COUNT(m.id) FROM "Match" m JOIN League l ON l.id=m.league_id GROUP BY l.name',
      tables=("League",), group="<League.name>", links=(("Match", "league_id", "League", "id"),)),
    q("q03", "Total goals per season", "Match", "<Match.season>, SUM(<Match.home_team_goal>+<Match.away_team_goal>)",
      'SELECT season, SUM(home_team_goal+away_team_goal) FROM "Match" GROUP BY season', group="<Match.season>",
      meas=(("Match", "home_team_goal"), ("Match", "away_team_goal"))),
    q("q04", "Leagues per country", "League", "<Country.name>, COUNT(<League.id>)",
      "SELECT c.name, COUNT(l.id) FROM League l JOIN Country c ON c.id=l.country_id GROUP BY c.name",
      tables=("Country",), group="<Country.name>", links=(("League", "country_id", "Country", "id"),)),
    q("q05", "Matches per country", "Match", "<Country.name>, COUNT(<Match.id>)",
      'SELECT c.name, COUNT(m.id) FROM "Match" m JOIN Country c ON c.id=m.country_id GROUP BY c.name',
      tables=("Country",), group="<Country.name>", links=(("Match", "country_id", "Country", "id"),)),
    q("q06", "Average overall rating per player", "Player_Attributes", "<Player.player_name>, AVG(<Player_Attributes.overall_rating>)",
      "SELECT p.player_name, AVG(a.overall_rating) FROM Player_Attributes a JOIN Player p ON p.player_api_id=a.player_api_id GROUP BY p.player_name",
      tables=("Player",), group="<Player.player_name>", meas=(("Player_Attributes", "overall_rating"),),
      links=(("Player_Attributes", "player_api_id", "Player", "player_api_id"),)),
    q("q07", "Home goals per home team", "Match", "<Team.team_long_name>, SUM(<Match.home_team_goal>)",
      'SELECT t.team_long_name, SUM(m.home_team_goal) FROM "Match" m JOIN Team t ON t.team_api_id=m.home_team_api_id GROUP BY t.team_long_name',
      tables=("Team",), group="<Team.team_long_name>", meas=(("Match", "home_team_goal"),), links=(("Match", "home_team_api_id", "Team", "team_api_id"),)),
    q("q08", "Average build-up play speed per team", "Team_Attributes", "<Team.team_short_name>, AVG(<Team_Attributes.buildUpPlaySpeed>)",
      "SELECT t.team_short_name, AVG(a.buildUpPlaySpeed) FROM Team_Attributes a JOIN Team t ON t.team_api_id=a.team_api_id GROUP BY t.team_short_name",
      tables=("Team",), group="<Team.team_short_name>", meas=(("Team_Attributes", "buildUpPlaySpeed"),),
      links=(("Team_Attributes", "team_api_id", "Team", "team_api_id"),)),
    q("q09", "Rated players per preferred foot", "Player_Attributes", "<Player_Attributes.preferred_foot>, COUNT(DISTINCT <Player_Attributes.player_api_id>)",
      "SELECT preferred_foot, COUNT(DISTINCT player_api_id) FROM Player_Attributes GROUP BY preferred_foot", group="<Player_Attributes.preferred_foot>"),
    q("q10", "Average player height by birth year", "Player", "SUBSTR(<Player.birthday>,1,4), AVG(<Player.height>)",
      "SELECT SUBSTR(birthday,1,4), AVG(height) FROM Player GROUP BY SUBSTR(birthday,1,4)", group="SUBSTR(<Player.birthday>,1,4)",
      meas=(("Player", "height"),)),
]
# One large table only (run with a copy that holds only this table; no links possible). Written before the run.
SINGLE_TABLE = "Player_Attributes"
SINGLE_QUESTIONS = [
    {"id": "s1", "kind": "figure", "text": "Average overall rating", "cols": [("Player_Attributes", "overall_rating")]},
    {"id": "s2", "kind": "month", "text": "Average overall rating in one month (2015-09)",
     "cols": [("Player_Attributes", "overall_rating"), ("Player_Attributes", "date")]},
    {"id": "s3", "kind": "two periods", "text": "Average overall rating 2010 versus 2015",
     "cols": [("Player_Attributes", "overall_rating"), ("Player_Attributes", "date")]},
    {"id": "s4", "kind": "breakdown", "text": "Average overall rating by preferred foot",
     "cols": [("Player_Attributes", "overall_rating"), ("Player_Attributes", "preferred_foot")]},
    {"id": "s5", "kind": "trend", "text": "Average overall rating per year",
     "cols": [("Player_Attributes", "overall_rating"), ("Player_Attributes", "date")]},
]
