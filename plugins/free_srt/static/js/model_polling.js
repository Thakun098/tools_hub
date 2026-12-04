export function shouldPollModels(models) {
  return models.some(model => model.status === 'downloading' || model.status === 'cancelling');
}
