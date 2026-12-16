// Hosted agents run in the delegated agent subnet without public egress, so they reach the Foundry account through a
// private endpoint; inbound public access is left as it is for the delivery machine.
param location string
param tags object
param token string
param accountId string
param privateEndpointSubnetId string
param virtualNetworkId string

var zones = [
  'privatelink.cognitiveservices.azure.com'
  'privatelink.openai.azure.com'
  'privatelink.services.ai.azure.com'
]

resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'pe-gg-foundry-${token}'
  location: location
  tags: tags
  properties: {
    subnet: { id: privateEndpointSubnetId }
    privateLinkServiceConnections: [
      { name: 'foundry', properties: { privateLinkServiceId: accountId, groupIds: [ 'account' ] } }
    ]
  }
}
resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' = [for name in zones: {
  name: name
  location: 'global'
}]
resource link 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [for (name, index) in zones: {
  parent: zone[index]
  name: 'foundry'
  location: 'global'
  properties: { registrationEnabled: false, virtualNetwork: { id: virtualNetworkId } }
}]
resource group 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: endpoint
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [for (name, index) in zones: { name: replace(name, '.', '-'), properties: { privateDnsZoneId: zone[index].id } }]
  }
}
