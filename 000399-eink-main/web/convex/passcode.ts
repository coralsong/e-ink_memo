// Deliberately simple gate, not real security. Change the passcode with:
//   npx convex env set PASSCODE <new-passcode>          (dev)
//   npx convex env set PASSCODE <new-passcode> --prod   (production)
const DEFAULT_PASSCODE = "0000";

export function passcodeMatches(passcode: string): boolean {
  return passcode === (process.env.PASSCODE ?? DEFAULT_PASSCODE);
}

export function requirePasscode(passcode: string): void {
  if (!passcodeMatches(passcode)) throw new Error("Wrong passcode");
}
