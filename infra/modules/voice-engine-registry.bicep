// Dedicated to the voice engine image so the Foundry project identity never gets pull access to the shared registry.
param location string
param tags object
@minLength(1)
param token string
param projectPrincipalId string

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'crve${token}'
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}
resource projectPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: registry
  name: guid(registry.id, projectPrincipalId, 'voice-engine-project-pull')
  properties: {
    principalId: projectPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
    description: 'Foundry hosted agents pull the voice engine image from this dedicated registry only.'
  }
}
output registryName string = registry.name
