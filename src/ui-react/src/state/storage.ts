/** localStorage that never throws (private mode, quota, disabled storage): as v1's `store`. */
export const store = {
  get(key: string): string | null {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  set(key: string, value: string): void {
    try {
      localStorage.setItem(key, value);
    } catch {
      /* storage full or disabled: the chat still works, it is just not kept */
    }
  },
};
