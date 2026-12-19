"""Pure continuity checks for the capture client. No access to Git or the network."""


def require_continuity(*, ambiguous, origin, observed, evidence, relocated):
    if ambiguous or (relocated and observed is None):
        raise RuntimeError("Uncertain location. Review identity before sending proposals.")
    if observed is not None and observed not in (origin, evidence):
        raise RuntimeError("Different occupant. Review the missing or superseded move first.")
