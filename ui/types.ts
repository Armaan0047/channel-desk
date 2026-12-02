export type Row = Record<string, any>;
export type Field = [string, string, string?, any?];

export interface WorkspaceProps {
  cid: number;
  ch: Row;
  data: Row;
  days: string;
  setDays: (v: string) => void;
  query: string;
  busy: boolean;
  onSelectChannel: (id: number) => void;
  onGo: (page: string) => void;
  onModal: (name: string) => void;
  onPost: (action: string, fields?: Row, media?: File) => Promise<void>;
  onNotice: (msg: string) => void;
  onRefresh: () => Promise<void>;
  onImportMedia?: () => void;
  onImportCredential?: () => void;
  renderTable: (title: string, items: Row[], columns: string[]) => React.ReactNode;
}
