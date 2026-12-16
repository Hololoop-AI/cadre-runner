// The few Node functions the browser checks use (Header.layout.test.tsx); the app runs in a
// browser, so the project carries no Node types.
declare module 'node:fs' {
  export function readFileSync(path: URL, encoding: 'utf8'): string;
  export function existsSync(path: string): boolean;
  export function readdirSync(path: string): string[];
}
declare module 'node:os' {
  export function homedir(): string;
}
