import type { WorkflowId } from '../types';
import { Select } from './ui';

export function WorkflowPicker({ value, onChange }: {
  value: WorkflowId;
  onChange: (value: WorkflowId) => void;
}) {
  return (
    <div className="space-y-1.5">
      <label className="flex items-center gap-3 text-meta">
        <span className="text-(--text-secondary)">工作流</span>
        <Select className="min-w-0 flex-1" value={value} onChange={e => onChange(e.target.value as WorkflowId)}>
          <option value="montage">混剪</option>
          <option value="climb">爬坡挑战</option>
        </Select>
      </label>
      {value === 'climb' && (
        <p className="text-xs leading-relaxed text-(--text-secondary)">
          关联遥测并核验两个画面事件点后选赛段。按拍摄时间原速剪辑，保留原声，叠加进度与成绩卡。
        </p>
      )}
    </div>
  );
}
