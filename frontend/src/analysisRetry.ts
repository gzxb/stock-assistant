export function canRetryAnalysis(record:any):boolean {
  if(record?.result_status==='stale')return false;
  if(!record?.input||['queued','collecting','analyzing'].includes(record.status))return false;
  if(['failed','cancelled','interrupted'].includes(record.status))return true;
  const pipeline=record.input.analysis_pipeline;
  if(['failed','partial','cancelled','interrupted'].includes(pipeline?.status))return true;
  return (pipeline?.stages||[]).some((stage:any)=>stage.status!=='completed'||!!stage.assessment_error);
}
