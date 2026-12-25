import { describe, expect, it } from "vitest";
import { validateRolePanelOptions, type RolePanelOptionDraft } from "./rolePanelValidation";

const option = (emoji: string, label = "Gamer", role_id = "123"): RolePanelOptionDraft => ({
  emoji,
  label,
  role_id,
});

describe("role panel option validation", () => {
  it("requires every option to have a label and an assignable role", () => {
    expect(validateRolePanelOptions("buttons", [
      option("🎮"),
      option("🎨", " ", "456"),
    ])).toEqual({ valid: false, error: "Add a label for option 2." });

    expect(validateRolePanelOptions("select", [
      option("", "Gamer"),
      option("", "Artist", " "),
    ])).toEqual({ valid: false, error: "Choose a Discord role for option 2." });
  });

  it("requires each panel option to use a different Discord role", () => {
    expect(validateRolePanelOptions("buttons", [
      option("", "Gamer", "123"),
      option("", "Artist", "123"),
    ])).toEqual({
      valid: false,
      error: "Each panel option must use a different Discord role. Options 1 and 2 use the same role.",
    });
  });

  it("requires an emoji for every reaction option", () => {
    expect(validateRolePanelOptions("reaction", [
      option("🎮"),
      option(" ", "Artist", "456"),
    ])).toEqual({ valid: false, error: "Add an emoji for reaction option 2." });
  });

  it("rejects duplicate Unicode reaction emojis after whitespace and variation normalization", () => {
    expect(validateRolePanelOptions("reaction", [
      option(" 🎮 "),
      option("🎮\uFE0F", "Artist", "456"),
    ])).toEqual({
      valid: false,
      error: "Reaction emojis must be unique. Options 1 and 2 use the same emoji.",
    });
  });

  it("detects the same Discord custom emoji ID even if its name or animated marker differs", () => {
    expect(validateRolePanelOptions("reaction", [
      option("<:game:123456789>"),
      option("<a:renamed:123456789>", "Artist", "456"),
    ])).toEqual({
      valid: false,
      error: "Reaction emojis must be unique. Options 1 and 2 use the same emoji.",
    });
  });

  it("only treats well-formed Discord custom emoji mentions as custom IDs", () => {
    expect(validateRolePanelOptions("reaction", [
      option("<:x:123456789>"),
      option("<a:renamed:123456789>", "Artist", "456"),
    ])).toEqual({
      valid: true,
      options: [
        option("<:x:123456789>"),
        option("<a:renamed:123456789>", "Artist", "456"),
      ],
    });
  });

  it("allows optional emojis for button and dropdown panels", () => {
    for (const panelType of ["buttons", "select"] as const) {
      expect(validateRolePanelOptions(panelType, [
        option("", "Gamer"),
        option("🎨", "Artist", "456"),
      ])).toEqual({
        valid: true,
        options: [
          option("", "Gamer"),
          option("🎨", "Artist", "456"),
        ],
      });
    }
  });

  it("matches the API label and emoji length limits", () => {
    expect(validateRolePanelOptions("buttons", [
      option("", "x".repeat(81), "123"),
    ])).toEqual({
      valid: false,
      error: "Option 1 label cannot exceed 80 characters.",
    });
    expect(validateRolePanelOptions("reaction", [
      option("x".repeat(66)),
    ])).toEqual({
      valid: false,
      error: "Option 1 emoji cannot exceed 65 characters.",
    });
    expect(validateRolePanelOptions("select", [
      option("x".repeat(101)),
    ])).toEqual({
      valid: false,
      error: "Option 1 emoji cannot exceed 100 characters.",
    });
  });

  it("returns trimmed values and rejects empty or over-limit option lists", () => {
    expect(validateRolePanelOptions("buttons", [
      option("  ", "  Gamer  ", " 123 "),
    ])).toEqual({
      valid: true,
      options: [option("", "Gamer", "123")],
    });
    expect(validateRolePanelOptions("buttons", [])).toEqual({
      valid: false,
      error: "A role panel must contain between 1 and 25 options.",
    });
    expect(validateRolePanelOptions("buttons", Array.from({ length: 26 }, (_, i) => option("", `Role ${i}`, String(i + 1)))).valid).toBe(false);
  });
});
