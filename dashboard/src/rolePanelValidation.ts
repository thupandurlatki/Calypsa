export type RolePanelType = "reaction" | "buttons" | "select";

export type RolePanelOptionDraft = {
  emoji: string;
  label: string;
  role_id: string;
};

export type RolePanelOption = {
  emoji: string;
  label: string;
  role_id: string;
};

export type RolePanelOptionsValidation =
  | { valid: true; options: RolePanelOption[] }
  | { valid: false; error: string };

function emojiIdentity(value: string): string {
  const emoji = value.trim().normalize("NFC");
  // Discord custom emoji IDs identify the underlying emoji even if its name
  // or animated marker differs between two textual mentions.
  const customEmoji = emoji.match(/^<a?:[A-Za-z0-9_]{2,32}:(\d{1,20})>$/);
  if (customEmoji) return `discord:${customEmoji[1]}`;

  // Variation selector 16 is presentation-only for many emoji sequences.
  return `unicode:${emoji.replace(/\uFE0F/g, "").toLocaleLowerCase("en-US")}`;
}

export function validateRolePanelOptions(
  panelType: RolePanelType,
  drafts: readonly RolePanelOptionDraft[],
): RolePanelOptionsValidation {
  if (drafts.length < 1 || drafts.length > 25) {
    return { valid: false, error: "A role panel must contain between 1 and 25 options." };
  }

  const options = drafts.map((draft) => ({
    emoji: draft.emoji.trim(),
    label: draft.label.trim(),
    role_id: draft.role_id.trim(),
  }));

  for (let index = 0; index < options.length; index += 1) {
    const option = options[index];
    const number = index + 1;
    if (!option.label) {
      return { valid: false, error: `Add a label for option ${number}.` };
    }
    if (option.label.length > 80) {
      return { valid: false, error: `Option ${number} label cannot exceed 80 characters.` };
    }
    if (!option.role_id) {
      return { valid: false, error: `Choose a Discord role for option ${number}.` };
    }
    if (panelType === "reaction" && !option.emoji) {
      return { valid: false, error: `Add an emoji for reaction option ${number}.` };
    }
    if (panelType === "reaction" && option.emoji.length > 65) {
      return { valid: false, error: `Option ${number} emoji cannot exceed 65 characters.` };
    }
    if (panelType !== "reaction" && option.emoji.length > 100) {
      return { valid: false, error: `Option ${number} emoji cannot exceed 100 characters.` };
    }
    const duplicateRoleIndex = options.findIndex((candidate, candidateIndex) => (
      candidateIndex < index && candidate.role_id === option.role_id
    ));
    if (duplicateRoleIndex !== -1) {
      return {
        valid: false,
        error: `Each panel option must use a different Discord role. Options ${duplicateRoleIndex + 1} and ${number} use the same role.`,
      };
    }
  }

  if (panelType === "reaction") {
    const seen = new Map<string, number>();
    for (let index = 0; index < options.length; index += 1) {
      const key = emojiIdentity(options[index].emoji);
      const previous = seen.get(key);
      if (previous !== undefined) {
        return {
          valid: false,
          error: `Reaction emojis must be unique. Options ${previous + 1} and ${index + 1} use the same emoji.`,
        };
      }
      seen.set(key, index);
    }
  }

  return { valid: true, options };
}
