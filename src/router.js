export function parseRoute(pathname) {
  const parts = pathname.split("/").filter(Boolean);
  if (parts.length === 0) {
    return { name: "gamePicker" };
  }
  if (parts[0] === "r" && parts[1]) {
    if (parts[2] === "display") {
      return { name: "display", code: parts[1].toUpperCase() };
    }
    return { name: "room", code: parts[1].toUpperCase() };
  }
  if (parts[0] === "sentence") {
    return { name: "sentenceHome" };
  }
  if (parts[0] === "account") {
    return { name: "account" };
  }
  if (parts[0] === "online") {
    return { name: "online" };
  }
  if (parts[0] === "friends") {
    return { name: "friends" };
  }
  if (parts[0] === "i" && parts[1]) {
    return { name: "invite", code: parts[1].toLowerCase() };
  }
  if (parts[0] === "ideas") {
    return { name: "ideas" };
  }
  if (parts[0] === "rooms") {
    return { name: "rooms" };
  }
  if (parts[0] === "profile") {
    return { name: parts[1] === "edit" ? "profileEdit" : "settings" };
  }
  if (parts[0] === "settings") {
    return { name: parts[1] === "privacy" ? "privacy" : "settings" };
  }
  if (parts[0] === "coins") {
    return { name: "coins" };
  }
  if (parts[0] === "terms") {
    return { name: "terms" };
  }
  if (parts[0] === "contact") {
    return { name: "contact" };
  }
  if (parts[0] === "mirage") {
    if (parts[1] === "r" && parts[2]) {
      if (parts[3] === "display") {
        return { name: "mirageDisplay", code: parts[2].toUpperCase() };
      }
      return { name: "mirageRoom", code: parts[2].toUpperCase() };
    }
    return { name: "mirageHome" };
  }
  if (parts[0] === "hat") {
    if (parts[1] === "r" && parts[2]) {
      if (parts[3] === "display") {
        return { name: "hatDisplay", code: parts[2].toUpperCase() };
      }
      return { name: "hatRoom", code: parts[2].toUpperCase() };
    }
    return { name: "hatHome" };
  }
  if (parts[0] === "reverse") {
    if (parts[1] === "r" && parts[2]) {
      if (parts[3] === "display") {
        return { name: "reverseDisplay", code: parts[2].toUpperCase() };
      }
      return { name: "reverseRoom", code: parts[2].toUpperCase() };
    }
    return { name: "reverseHome" };
  }
  if (parts[0] === "fanty") {
    if (parts[1] === "submit") {
      return { name: "fantySubmit" };
    }
    if (parts[1] === "r" && parts[2]) {
      if (parts[3] === "display") {
        return { name: "fantyDisplay", code: parts[2].toUpperCase() };
      }
      return { name: "fantyRoom", code: parts[2].toUpperCase() };
    }
    return { name: "fantyHome" };
  }
  return { name: "gamePicker" };
}

export function navigate(path) {
  window.history.pushState({}, "", path);
  window.dispatchEvent(new Event("vecherinka:navigate"));
}
